//! WHAT IS BEING MARKED AS REVIEWED — the SUBJECT of a review-approval action,
//! computed rather than described.
//!
//! # The defect this closes
//!
//! The first card the four-voice composer produced named the shape of the risk
//! well and never named its subject:
//!
//! > **Claude says:** I'm marking this code review as approved, which I say will
//! > unblock a spec update I made.
//! >
//! > **Owlka checked:** I confirmed this writes a 'review approved' record for
//! > this project folder (`project-docs-wave4`) …
//!
//! "A spec update I made" names nothing. `project-docs-wave4` is a directory on
//! disk and means nothing to the person deciding. The card north star is
//! DECISION-SUFFICIENCY: he must be able to decide without knowing anything
//! about the command — and a card that describes a risk about an unnamed thing
//! fails that however well the risk is phrased. (In this instance the subject
//! was a change to the document describing how these very cards are written,
//! which would have been both meaningful and pointed.)
//!
//! # Why this is COMPUTED and not prompted
//!
//! The computed facts on that row said, in full: *"Change a file that controls
//! Owlka's safety checks."* The writer was never given the subject, so it did
//! what a writer with a gap always does — it filled the gap from what it could
//! see, which was a path. Adding "name the change" to the prompt would have
//! changed nothing: **a fact that is not computed and handed over is invented or
//! omitted.** That is the failure the whole four-voice redesign exists to end,
//! so the subject is resolved here, deterministically, from the repository the
//! command names, and the slot guard then REQUIRES the card to carry it
//! ([`crate::slots::SubjectRequirement`]).
//!
//! # What is reachable at card-writing time
//!
//! This runs on the BACKGROUND upgrade seam (never the blocking hook), next to
//! the existing pre-fetch and [`crate::target_inspect`] probes, so a bounded
//! subprocess is affordable here in a way it is not on the gate path.
//!
//! | Fact | How | Always available? |
//! | --- | --- | --- |
//! | branch | `git rev-parse --abbrev-ref HEAD` | yes, local |
//! | change title | `gh pr view --json title`, else the newest commit subject | PR title needs network + auth; the commit subject is always local |
//! | files it touches | `git diff --name-only <default>...HEAD` | yes, local |
//! | how many commits | `git rev-list --count <default>..HEAD` | yes, local |
//!
//! The PR title is tried FIRST because it is the human-written name of the
//! change, and is bounded hard: one `gh` call, [`GH_TIMEOUT`], failure is
//! silently the commit subject. Nothing here mutates anything: every command is
//! a read.
//!
//! # When it cannot be resolved
//!
//! The card must then say what it could not determine, and must NOT substitute a
//! path. [`ReviewSubject::unresolved`] carries the plain-English gap and
//! [`crate::slots::slot_defects`] holds the card to stating it.

use std::io::Read as _;
#[cfg(unix)]
use std::os::unix::process::CommandExt as _;
use std::path::{Path, PathBuf};
use std::process::Stdio;
use std::sync::mpsc;
use std::thread;
use std::time::{Duration, Instant};

use crate::slots::SubjectRequirement;

/// Per-`git` call cap. Local reads answer in milliseconds; this is a hang bound.
pub const GIT_TIMEOUT: Duration = Duration::from_secs(5);
/// Cap for the ONE `gh` call. It talks to the network, so it gets a longer
/// budget than git and exactly one attempt — the commit subject is always there
/// as the answer if it does not come back.
pub const GH_TIMEOUT: Duration = Duration::from_secs(6);
/// How many changed files the card may name before it says "and N more".
pub const MAX_NAMED_FILES: usize = 4;

/// Where the change's title came from, so the card can be honest about it.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum TitleSource {
    /// The pull request's own title — the human-written name of the change.
    PullRequest,
    /// The newest commit's subject line.
    Commit,
}

/// The resolved answer to "what, in words a non-coder recognises, is being
/// marked as reviewed?".
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct ReviewSubject {
    /// The repository, by the name it has on GitHub where that is resolvable,
    /// else the folder's own name.
    pub repo: String,
    /// The branch the approval is being recorded against.
    pub branch: Option<String>,
    /// The change's title.
    pub title: Option<String>,
    pub title_source: Option<TitleSource>,
    /// The files the change touches, capped at [`MAX_NAMED_FILES`].
    pub files: Vec<String>,
    /// How many further files there are beyond those named.
    pub more_files: usize,
    /// How many commits the change carries.
    pub commits: Option<u32>,
    /// What could NOT be determined, in plain English. Empty when the subject
    /// resolved. When non-empty the card must SAY this rather than fall back to
    /// naming a folder.
    pub unresolved: Vec<String>,
}

impl ReviewSubject {
    /// True when the subject is resolved well enough for the card to name it.
    /// A title is the thing a person recognises; without one there is no
    /// subject, only a location.
    pub fn is_resolved(&self) -> bool {
        self.title.as_deref().map(str::trim).is_some_and(|t| !t.is_empty())
    }

    /// The computed-facts block handed to the writer and the investigator. It
    /// is DATA, phrased so the writer can lift it into the Owlka-checked voice
    /// without re-deriving anything.
    pub fn facts_block(&self) -> String {
        let mut out = String::from("WHAT IS BEING MARKED AS REVIEWED (computed — say this on the card):\n");
        match (&self.title, self.title_source) {
            (Some(t), Some(TitleSource::PullRequest)) if !t.trim().is_empty() => {
                out.push_str(&format!("  the change titled \"{}\" (its pull request's own title)\n", t.trim()));
            }
            (Some(t), _) if !t.trim().is_empty() => {
                out.push_str(&format!("  the change titled \"{}\" (its newest commit's subject)\n", t.trim()));
            }
            _ => {}
        }
        if let Some(b) = &self.branch {
            out.push_str(&format!("  on the line of work named {b}, in the project {}\n", self.repo));
        } else {
            out.push_str(&format!("  in the project {}\n", self.repo));
        }
        if let Some(n) = self.commits {
            out.push_str(&format!("  {n} commit(s) of work\n"));
        }
        if !self.files.is_empty() {
            let more = if self.more_files > 0 {
                format!(" and {} more", self.more_files)
            } else {
                String::new()
            };
            out.push_str(&format!("  it changes: {}{more}\n", self.files.join(", ")));
        }
        for u in &self.unresolved {
            out.push_str(&format!("  COULD NOT DETERMINE: {u}\n"));
        }
        out
    }

    /// The requirement the slot guard holds the card to.
    pub fn requirement(&self) -> SubjectRequirement {
        SubjectRequirement {
            subject: self
                .title
                .clone()
                .map(|t| t.trim().to_string())
                .filter(|t| !t.is_empty())
                .unwrap_or_else(|| format!("the work in the project {}", self.repo)),
            anchors: self.anchors(),
            unresolved: (!self.is_resolved()).then(|| {
                if self.unresolved.is_empty() {
                    "what change is being marked as reviewed".to_string()
                } else {
                    self.unresolved.join("; ")
                }
            }),
        }
    }

    /// The distinctive word-stems the card must carry to count as having named
    /// the subject.
    ///
    /// Deliberately TOLERANT: these are matched as word PREFIXES anywhere in the
    /// Owlka-checked voice, so "record" satisfies "recording" and the writer may
    /// paraphrase freely. The guard's job is to catch a card that named NOTHING
    /// — the shipped card scored one anchor out of the five its subject offered
    /// — not to police the wording. A strict quote-the-title rule would be the
    /// non-convergence trap this repo has been paying for all week.
    pub fn anchors(&self) -> Vec<String> {
        let mut src = String::new();
        if let Some(t) = &self.title {
            src.push_str(t);
            src.push(' ');
        }
        if let Some(b) = &self.branch {
            src.push_str(b);
            src.push(' ');
        }
        for f in &self.files {
            src.push_str(f.rsplit('/').next().unwrap_or(f));
            src.push(' ');
        }
        crate::slots::anchor_words(&src)
    }
}

/// A subprocess runner: program, cwd, args → trimmed stdout, or `None` on any
/// non-zero exit / timeout / spawn failure. Injected so the resolver is testable
/// without a repository on disk.
pub type Runner<'a> = &'a mut dyn FnMut(&str, &Path, &[&str], Duration) -> Option<String>;

/// `record_review_approval`'s value-taking flags. Their FOLLOWING token is a value, not the repo path
/// — skipping it is what stops `--sha adf1a3b0` being read as the working copy (the blind card:
/// `action_cwd /`, the command carried `--sha adf1a3b0` AND the worktree path, and the resolver took
/// the sha as the repo because it only skipped the flag, never its value).
const REVIEW_VALUE_FLAGS: &[&str] = &["--sha", "--tag", "--verdict", "--role", "--author", "--reviewer"];

/// True for a token that names an ABSOLUTE path (the shape a repo/worktree arg
/// takes — `/Users/…/worktree` or `~/code/…`). The identity string `session/agent`
/// contains a slash but is not absolute, so this distinguishes the repo arg from
/// the other positionals record_review_approval takes.
fn looks_absolute_path(tok: &str) -> bool {
    tok.starts_with('/') || tok.starts_with("~/") || tok.starts_with("$HOME/") || tok.starts_with("${HOME}/")
}

/// The positional (non-flag, pre-shell-operator) arguments a `record_review_approval`
/// invocation carries, in order — value-flags and their values removed. `None`
/// when the command does not name the recorder at all.
fn review_positional_args(command: &str) -> Option<Vec<&str>> {
    let toks: Vec<&str> = command.split_whitespace().collect();
    let mut i = 0;
    // Find the recorder token.
    let mut seen = false;
    while i < toks.len() {
        let bare = toks[i].rsplit('/').next().unwrap_or(toks[i]);
        i += 1;
        if bare.starts_with("record_review_approval") {
            seen = true;
            break;
        }
    }
    if !seen {
        return None;
    }
    let mut out: Vec<&str> = Vec::new();
    while i < toks.len() {
        let t = toks[i];
        // Stop at a shell operator — the rest belongs to another command.
        if matches!(t, "|" | "&&" | "||" | ";" | ">" | ">>" | "2>&1" | "<") {
            break;
        }
        if t.starts_with('-') {
            // A `--flag=value` token carries its own value. A bare value-flag
            // consumes the NEXT token as its value (so it is never mistaken for
            // the repo path). Every other flag is skipped on its own.
            if !t.contains('=') && REVIEW_VALUE_FLAGS.contains(&t) {
                i += 1; // skip the value too
            }
            i += 1;
            continue;
        }
        out.push(t);
        i += 1;
    }
    Some(out)
}

/// Does this command RECORD A CODE REVIEW as passed, and if so, which working
/// copy is it recording it for?
///
/// Deliberately NARROW. It recognises the one script that writes those records
/// (`record_review_approval`) and returns `None` for everything else — so no
/// other action class acquires a subject requirement it cannot satisfy.
///
/// The repo path is the recorder's FIRST positional argument, but an ABSOLUTE
/// path anywhere in the positionals wins over a bare token: the invocation is
/// `record_review_approval.sh <repo> <role> <session/agent>` and the identity
/// string also contains a slash, so "first absolute path" is what reliably picks
/// the worktree regardless of argument order and regardless of `cwd`. A missing
/// argument means the script defaults to the working directory, which is what it
/// does.
pub fn review_approval_target(command: &str, cwd: &Path) -> Option<PathBuf> {
    let positionals = review_positional_args(command)?;
    let chosen = positionals
        .iter()
        .find(|t| looks_absolute_path(t))
        .or_else(|| positionals.first())
        .copied();
    Some(match chosen {
        Some(p) => expand_home(p),
        None => cwd.to_path_buf(),
    })
}

/// The commit id the command names as the exact version under review
/// (`--sha <id>` / `--sha=<id>`), when it is a plausible git object id (7–40 hex
/// chars). This is what lets the card describe the CHANGE THAT WAS REVIEWED even
/// when the checkout's current HEAD has moved on — the reviewed sha, not "HEAD",
/// anchors the diff/title reads below. `None` when no `--sha` is present.
pub fn sha_from_command(command: &str) -> Option<String> {
    let is_hexish = |s: &str| {
        let s = s.trim();
        (7..=40).contains(&s.len()) && s.chars().all(|c| c.is_ascii_hexdigit())
    };
    let toks: Vec<&str> = command.split_whitespace().collect();
    for (i, t) in toks.iter().enumerate() {
        if let Some(v) = t.strip_prefix("--sha=") {
            if is_hexish(v) {
                return Some(v.trim().to_string());
            }
        }
        if *t == "--sha" {
            if let Some(v) = toks.get(i + 1) {
                if is_hexish(v) {
                    return Some(v.trim().to_string());
                }
            }
        }
    }
    None
}

fn expand_home(p: &str) -> PathBuf {
    for prefix in ["~/", "$HOME/", "${HOME}/"] {
        if let Some(rest) = p.strip_prefix(prefix) {
            if let Some(home) = std::env::var_os("HOME") {
                return PathBuf::from(home).join(rest);
            }
        }
    }
    PathBuf::from(p)
}

/// Walk up from `start` (bounded) to the working-copy root — the first ancestor
/// that itself contains a `.git` entry. Read-only (`.git` existence only, no
/// subprocess). `None` when no `.git` is found within the bound. The dir must
/// exist; a path that is not on disk resolves to nothing.
fn work_tree_root(start: &Path) -> Option<PathBuf> {
    let mut cur = if start.is_dir() { Some(start.to_path_buf()) } else { start.parent().map(Path::to_path_buf) };
    for _ in 0..64 {
        let dir = cur?;
        if dir.join(".git").exists() {
            return Some(dir);
        }
        cur = dir.parent().map(Path::to_path_buf);
    }
    None
}

/// Resolve, from the COMMAND's OWN CONTENT, the project checkout the action
/// concerns — so the read-only investigator can inspect the real repo even when
/// it was launched from a detached working directory (the confirmed blind-card
/// shape: `action_cwd /`). Priority, matching the fix brief:
///   1. an explicit `git -C <path>`;
///   2. the `record_review_approval` repo/worktree argument;
///   3. the absolute-path operands in the command, BUT ONLY when every one that
///      resolves to a git working copy resolves to the SAME one. A command that
///      names two different checkouts (e.g. `cp /repoA/x /repoB/x`) returns `None`
///      — this resolver has no role awareness, so it cannot tell the source of a
///      copy from its destination, and naming the wrong project confidently is
///      worse than the honest "could not determine". One repo, unambiguously, or
///      nothing.
/// Read-only, no subprocess, panic-free. `None` when the command names no
/// resolvable checkout, or names more than one (the caller then keeps its own
/// fallback → honest "could not determine").
pub fn repo_from_command(command: &str, _cwd: &Path) -> Option<PathBuf> {
    let toks: Vec<&str> = command.split_whitespace().collect();
    // 1. git -C <path>
    for w in toks.windows(2) {
        if w[0] == "-C" {
            let p = expand_home(w[1]);
            if p.is_dir() {
                return work_tree_root(&p).or(Some(p));
            }
        }
    }
    // 2. record_review_approval repo/worktree argument.
    if let Some(repo) = review_approval_target(command, _cwd) {
        if repo.is_dir() {
            return work_tree_root(&repo).or(Some(repo));
        }
    }
    // 3. Absolute-path operands, but ONLY if they agree on ONE working copy.
    // With no role awareness we cannot tell a copy's source from its
    // destination, so a command naming two checkouts is unresolvable here — the
    // caller falls back to the honest "could not determine" rather than guess.
    let mut root: Option<PathBuf> = None;
    for t in &toks {
        if !looks_absolute_path(t) {
            continue;
        }
        // Reject shell-unsafe / glob tokens — never guess a path we can't trust.
        if t.contains(|c: char| matches!(c, '"' | '\'' | '`' | '\\' | '*' | '?' | '[' | '$')) {
            continue;
        }
        let p = expand_home(t);
        if let Some(r) = work_tree_root(&p) {
            match &root {
                None => root = Some(r),
                Some(existing) if *existing != r => return None, // two distinct checkouts → ambiguous
                Some(_) => {}
            }
        }
    }
    root
}

/// The working directory the read-only INVESTIGATOR should run in. Prefers the
/// action's own `cwd` when it is a real project checkout; otherwise resolves the
/// repo the COMMAND names ([`repo_from_command`]), so a command launched from a
/// detached `cwd` (e.g. `/`) still gives the investigator's Read/Grep/LS tools
/// the real repository to read. Falls back to the action `cwd` unchanged when
/// nothing resolves (the investigator's own `resolve_cwd` then isolates it, and
/// the card degrades honestly). Read-only + panic-free.
pub fn investigator_cwd(command: &str, action_cwd: &Path) -> PathBuf {
    // A usable action cwd is a real directory that is itself inside a working
    // copy AND is not the filesystem root. `/` is a directory but reading the
    // change from it is exactly the failure this resolves.
    let action_ok = action_cwd.is_dir()
        && action_cwd.components().count() > 1
        && work_tree_root(action_cwd).is_some();
    if action_ok {
        return action_cwd.to_path_buf();
    }
    repo_from_command(command, action_cwd).unwrap_or_else(|| action_cwd.to_path_buf())
}

/// LIVE ENTRY: resolve the subject with real `git` + `gh`. Returns `None` when
/// the command is not a review-approval recording at all.
pub fn review_subject_for(command: &str, cwd: &Path) -> Option<ReviewSubject> {
    let mut run = |prog: &str, dir: &Path, args: &[&str], timeout: Duration| {
        run_readonly(prog, dir, args, timeout)
    };
    review_subject_with(command, cwd, &mut run)
}

/// [`review_subject_for`] parameterised on the runner, so the resolution logic
/// is unit-testable against scripted output with no repository on disk.
pub fn review_subject_with(command: &str, cwd: &Path, run: Runner<'_>) -> Option<ReviewSubject> {
    let repo_path = review_approval_target(command, cwd)?;
    let mut out = ReviewSubject {
        repo: repo_path
            .file_name()
            .map(|s| s.to_string_lossy().into_owned())
            .unwrap_or_else(|| repo_path.to_string_lossy().into_owned()),
        ..Default::default()
    };

    // Is it a working copy at all? Everything below is meaningless otherwise,
    // and saying so is better than reporting a folder name.
    //
    // BUG #2 (Wave D). This used to be decided by the SUBPROCESS CALL ALONE: a real linked worktree —
    // `git worktree add`, so its `.git` is a `gitdir:` FILE rather than a directory — was falsely told
    // "not a project working copy" whenever that one call did not come back with exactly "true", whatever
    // the reason (a `git` not reachable on whatever `$PATH` the app inherits, a timeout, a spawn
    // failure). Reproduced against a real linked worktree (see
    // `a_real_linked_worktree_resolves_even_when_ the_subprocess_call_fails`): the subprocess call itself
    // resolves a healthy `.git`-file worktree correctly every time it was tried, so the defect is not
    // "git can't see the worktree" — it is that this fact had exactly one way to be proven true and no
    // fallback when that one way failed for an unrelated, transient reason.
    //
    // `work_tree_root` answers the SAME question from the filesystem alone —
    // no subprocess, no `$PATH` dependency — and it already treats a `.git`
    // FILE as a working-copy marker (`Path::exists`, which is true for a file
    // or a directory). So a failed/timed-out/unreachable git call is now a
    // second opinion, not the only one: this still says "not a working copy"
    // whenever the directory plainly is not one (`work_tree_root` finds no
    // `.git` within the walk bound either), and per the card bar §2 an
    // unresolved subprocess call is not, by itself, evidence of anything — it
    // must not manufacture a caution fact for a directory that is cheaply,
    // verifiably a real working copy.
    let inside = run(
        "git",
        &repo_path,
        &["rev-parse", "--is-inside-work-tree"],
        GIT_TIMEOUT,
    );
    let is_working_copy =
        inside.as_deref().map(str::trim) == Some("true") || work_tree_root(&repo_path).is_some();
    if !is_working_copy {
        out.unresolved
            .push("what change is being approved — that folder is not a project working copy Owlka could read".into());
        return Some(out);
    }

    // The project's own name, as GitHub knows it — that is the name the approval
    // record is filed under, and the name a person recognises.
    if let Some(url) = run("git", &repo_path, &["remote", "get-url", "origin"], GIT_TIMEOUT) {
        if let Some(name) = repo_name_from_url(&url) {
            out.repo = name;
        }
    }

    out.branch = run("git", &repo_path, &["rev-parse", "--abbrev-ref", "HEAD"], GIT_TIMEOUT)
        .map(|s| s.trim().to_string())
        .filter(|s| !s.is_empty() && s != "HEAD");

    // THE EXACT VERSION UNDER REVIEW. When the command names a `--sha`, the card must describe THAT
    // commit's change, not merely the checkout's current HEAD: the reviewer states the sha it reviewed
    // (the independent-review rule), and it is the only anchor that stays correct if HEAD has since moved. The
    // sha is CORROBORATED against this checkout first (it must resolve to a commit here); if it does not,
    // the card says so plainly rather than silently describing the wrong version, and the title/diff fall
    // back to HEAD.
    let head_ref: String = match sha_from_command(command) {
        Some(s) => {
            let known = run(
                "git",
                &repo_path,
                &["rev-parse", "--verify", "--quiet", &format!("{s}^{{commit}}")],
                GIT_TIMEOUT,
            )
            .map(|o| !o.trim().is_empty())
            .unwrap_or(false);
            if known {
                s
            } else {
                out.unresolved.push(format!(
                    "the exact version being approved ({s}) — Owlka could not find that change \
                     in this checkout, so what follows describes its current state instead"
                ));
                "HEAD".to_string()
            }
        }
        None => "HEAD".to_string(),
    };

    // THE TITLE. The pull request's own title first — it is the human-written
    // name of the change — then the reviewed commit's subject, which is always
    // local and always there.
    if let Some(t) = run(
        "gh",
        &repo_path,
        &["pr", "view", "--json", "title", "-q", ".title"],
        GH_TIMEOUT,
    )
    .map(|s| s.trim().to_string())
    .filter(|s| !s.is_empty())
    {
        out.title = Some(t);
        out.title_source = Some(TitleSource::PullRequest);
    } else if let Some(t) = run("git", &repo_path, &["log", "-1", "--format=%s", &head_ref], GIT_TIMEOUT)
        .map(|s| s.trim().to_string())
        .filter(|s| !s.is_empty())
    {
        out.title = Some(t);
        out.title_source = Some(TitleSource::Commit);
    } else {
        out.unresolved
            .push("what the change is called — the project has no readable commit history".into());
    }

    // What it touches, and how much of it, against the project's main line —
    // measured up to the reviewed version (`head_ref`), not blindly to HEAD.
    if let Some(base) = default_branch(&repo_path, run) {
        let range = format!("origin/{base}...{head_ref}");
        if let Some(names) = run("git", &repo_path, &["diff", "--name-only", &range], GIT_TIMEOUT) {
            let all: Vec<String> = names
                .lines()
                .map(str::trim)
                .filter(|l| !l.is_empty())
                .map(str::to_string)
                .collect();
            out.more_files = all.len().saturating_sub(MAX_NAMED_FILES);
            out.files = all.into_iter().take(MAX_NAMED_FILES).collect();
        }
        let count_range = format!("origin/{base}..{head_ref}");
        out.commits = run("git", &repo_path, &["rev-list", "--count", &count_range], GIT_TIMEOUT)
            .and_then(|s| s.trim().parse::<u32>().ok());
    } else {
        out.unresolved
            .push("which files the change touches — Owlka could not tell which branch is this project's main line".into());
    }

    Some(out)
}

fn default_branch(repo: &Path, run: Runner<'_>) -> Option<String> {
    let out = run("git", repo, &["rev-parse", "--abbrev-ref", "origin/HEAD"], GIT_TIMEOUT)?;
    let b = out.trim().strip_prefix("origin/")?.trim().to_string();
    (!b.is_empty() && b != "HEAD").then_some(b)
}

/// `git@github.com:example-org/owlka-docs.git` → `owlka-docs`. The URL itself is
/// never carried anywhere (it can hold credentials); only the trailing name is.
fn repo_name_from_url(url: &str) -> Option<String> {
    let trimmed = url.trim().trim_end_matches('/');
    let last = trimmed.rsplit(['/', ':']).next()?;
    let name = last.trim_end_matches(".git").trim();
    (!name.is_empty()).then(|| name.to_string())
}

/// Run a READ-ONLY subprocess with a hard deadline, its own process group, and a
/// drained stdout. Same hardened shape as the pre-judge's git probe; `None` on
/// any non-zero exit, timeout or spawn failure — every caller above already
/// treats that as "could not determine", which is the honest card.
fn run_readonly(prog: &str, cwd: &Path, args: &[&str], timeout: Duration) -> Option<String> {
    if !cwd.is_dir() {
        return None;
    }
    let mut cmd = owlka_spawn::cmd(prog);
    cmd.args(args)
        .current_dir(cwd)
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::null());
    #[cfg(unix)]
    cmd.process_group(0);
    let mut child = cmd.spawn().ok()?;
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
    let mut backoff = Duration::from_millis(2);
    loop {
        match child.try_wait() {
            Ok(Some(status)) => {
                let out = rx.recv_timeout(Duration::from_secs(1)).unwrap_or_default();
                return status.success().then(|| out.trim().to_string());
            }
            Ok(None) => {
                if Instant::now() >= deadline {
                    let _ = child.kill();
                    let _ = child.wait();
                    return None;
                }
                thread::sleep(backoff);
                backoff = (backoff * 2).min(Duration::from_millis(40));
            }
            Err(_) => {
                let _ = child.kill();
                let _ = child.wait();
                return None;
            }
        }
    }
}


