//! Force-push computed facts — the J-8 / #264 mirror for the FORCE-push class.
//!
//! Live incident (screenshot): `git push -f origin HEAD:refs/heads/ia/my-computer-consolidation`
//! run from a shared iOS checkout at `~/code/TerminalApp` carded with the
//! headline "Force-update a branch on the code server" and the body "The exact
//! folder and repository this git command targets could not be determined" —
//! even though the BRANCH is literally in the refspec and `origin` is the
//! remote, both extractable from the command text alone.
//!
//! ROOT CAUSE. The routing probe [`probe_git`] BAILS to `None` on a detached
//! HEAD (`rev-parse --abbrev-ref HEAD` == "HEAD"), which is exactly the state a
//! `HEAD:refs/heads/X` push is made from. When that probe returned `None`, the
//! force branch of [`push_stakes_line`] fell to a blanket "could not be
//! determined" fog that threw away the branch + remote sitting in the command.
//! (git itself resolves a worktree's gitdir indirection natively, so a worktree
//! checked out on a real branch probes fine — the failure here is the detached
//! HEAD of the `HEAD:refs/heads/X` push, not the worktree link. Noted per the
//! task's worktree hypothesis: the fix works for BOTH because the target-branch
//! probe below never needs the current branch, so a worktree/detached-HEAD
//! checkout is handled the same as any other.)
//!
//! THIS MODULE is the surviving layer: a dedicated, read-only, target-branch
//! force-push probe that works even in detached HEAD / a worktree (it never
//! needs the CURRENT branch — the target is explicit in the refspec), plus
//! prose helpers so a force-push card ALWAYS states, at minimum, the branch and
//! remote extracted from the command, names the repo when it can be read, and
//! states plainly what would be overwritten (N commits, by WHOM) or that the
//! lease protects it. FACTS ONLY — routing ([`decide_bucket`]), the T2
//! force-push-to-main catastrophe, and the catastrophe/disclosure flags are all
//! untouched; the parsed `explicit_branch` (which routing keys on) is left
//! exactly as-is and `refs/heads/` is stripped for DISPLAY only.

use std::path::Path;

use owlka_approval_contract::PreJudgeBucket;

use super::*;

/// The most authors a single force-push card names before collapsing to
/// "and others" (keeps the stakes short on a wide divergent range).
const FORCE_MAX_AUTHORS: usize = 3;

/// The short DISPLAY form of a refspec destination: strip a leading
/// `refs/heads/` so `refs/heads/ia/my-computer-consolidation` shows as
/// `ia/my-computer-consolidation`. A plain branch name (`feature`, `ia/x`)
/// passes through unchanged. DISPLAY-ONLY: the parsed `explicit_branch` that
/// [`decide_bucket`] compares against the default branch is never rewritten, so
/// routing (and the T2 force-push-to-main rule) is byte-identical.
pub(crate) fn short_branch_ref(raw: &str) -> String {
    raw.strip_prefix("refs/heads/").unwrap_or(raw).to_string()
}

/// What forcing the push would do to the target branch on the server. Every
/// variant is COMPUTED from a read-only, time-bounded probe against the actual
/// target ref; anything that could not be read is `Unknown`, never invented.
#[derive(Debug, Clone)]
pub(crate) enum Overwrite {
    /// The target branch has no remote-tracking ref in this checkout — forcing
    /// CREATES it, or this checkout simply has never fetched it. Whether it
    /// would overwrite server-only work cannot be confirmed from here.
    NewOrUnfetched,
    /// The server branch is fully contained in what is being pushed (a clean
    /// fast-forward) — forcing discards nothing on the server.
    Nothing,
    /// The server branch carries commits NOT in the pushed source — forcing
    /// DISCARDS them. `authors` names who wrote them (deduped, first-seen order,
    /// capped by `capped`).
    Discards {
        count: u32,
        authors: Vec<String>,
        capped: bool,
    },
    /// The server state could not be read (dir unresolvable / probe failed /
    /// suspect target) — stated as unknown, never invented.
    Unknown,
}

/// Read-only computed facts for ONE force push, used ONLY by the prose (never
/// routing — the #264 pattern).
#[derive(Debug, Clone)]
pub(crate) struct ForcePushFacts {
    /// Server-side repo display name (from the target remote's URL, else the
    /// local toplevel basename). `None` when neither could be read. The URL
    /// itself is never echoed (it can carry credentials); only the trailing
    /// repo name is used, exactly as [`probe_git`] does.
    pub(crate) repo: Option<String>,
    /// What forcing the push would overwrite on the target branch.
    pub(crate) overwrite: Overwrite,
}

/// Probe read-only force-push facts for `push` in its EFFECTIVE directory
/// `cwd` — WITHOUT needing the current branch, so it works in a detached HEAD /
/// worktree checkout (the incident state). `None` when `cwd` is not a usable
/// work tree at all (the stakes then fall back to the command-extracted
/// branch + remote and state the folder as uncertain).
pub(crate) fn probe_force_push(cwd: &Path, push: &GitPush, remote: &str) -> Option<ForcePushFacts> {
    // Must be inside a work tree; git resolves a worktree's gitdir link itself,
    // so a worktree checkout answers "true" here exactly like a plain clone.
    if run_git(cwd, &["rev-parse", "--is-inside-work-tree"], GIT_TIMEOUT).as_deref() != Some("true")
    {
        return None;
    }
    // Server-side repo display name from the target remote's URL, else the local
    // toplevel basename (same derivation + credential-safety as `probe_git`).
    let repo = run_git(cwd, &["remote", "get-url", remote], GIT_TIMEOUT)
        .as_deref()
        .and_then(repo_name_from_url)
        .or_else(|| {
            run_git(cwd, &["rev-parse", "--show-toplevel"], GIT_TIMEOUT)
                .as_deref()
                .map(basename)
                .filter(|s| !s.is_empty())
        });
    let overwrite = probe_overwrite(cwd, push, remote);
    Some(ForcePushFacts { repo, overwrite })
}

/// What a force of `push` would overwrite on its target branch, computed against
/// the actual target's remote-tracking ref (never the current branch's upstream
/// when a different branch is named — the J-8 wrong-target class).
fn probe_overwrite(cwd: &Path, push: &GitPush, remote: &str) -> Overwrite {
    // A target we cannot trust (suspect refspec, a literal URL, or a
    // multi-remote compound whose first remote cannot vouch for the rest) → no
    // single trustworthy target ref to measure against.
    if push.refspec_suspect || push.targets_url || push.remote_mismatch {
        return Overwrite::Unknown;
    }
    // No explicit target → the force targets the CURRENT branch; measure against
    // its upstream. A detached HEAD has no upstream → Unknown (stated honestly).
    let Some(raw_target) = push.explicit_branch.as_deref() else {
        return probe_overwrite_current(cwd);
    };
    let target = short_branch_ref(raw_target);
    if !valid_ref_token(&target) {
        return Overwrite::Unknown;
    }
    let src = push.src_ref.clone().unwrap_or_else(|| "HEAD".to_string());
    if !(src == "HEAD" || valid_ref_token(&src)) {
        return Overwrite::Unknown;
    }
    // The pushed source must resolve to a commit; if it does not we cannot
    // measure the divergence honestly.
    if run_git(cwd, &["rev-parse", "--verify", &format!("{src}^{{commit}}")], GIT_TIMEOUT).is_none()
    {
        return Overwrite::Unknown;
    }
    let remote_ref = format!("refs/remotes/{remote}/{target}");
    if run_git(cwd, &["rev-parse", "--verify", &format!("{remote_ref}^{{commit}}")], GIT_TIMEOUT)
        .is_none()
    {
        // No local record of the server's copy of this branch: either it does
        // not exist there yet, or this checkout has not fetched it.
        return Overwrite::NewOrUnfetched;
    }
    overwrite_from_range(cwd, &src, &remote_ref)
}

/// Overwrite facts for a force push to the CURRENT branch (no explicit target).
/// The discarded commits are the ones on the upstream but not on `HEAD`.
fn probe_overwrite_current(cwd: &Path) -> Overwrite {
    let (_ahead, behind, upstream_known) = probe_ahead_behind(cwd);
    if !upstream_known {
        // No upstream configured (or detached HEAD) → nothing to measure against.
        return Overwrite::Unknown;
    }
    if behind == 0 {
        return Overwrite::Nothing;
    }
    let (authors, capped) = range_authors(cwd, "HEAD", "@{upstream}");
    Overwrite::Discards { count: behind, authors, capped }
}

/// Overwrite facts from the range `src..remote_ref` (commits on the server
/// branch not contained in the pushed source — exactly what a force discards).
fn overwrite_from_range(cwd: &Path, src: &str, remote_ref: &str) -> Overwrite {
    let range = format!("{src}..{remote_ref}");
    let Some(count) = run_git(cwd, &["rev-list", "--count", &range], GIT_TIMEOUT)
        .and_then(|s| s.trim().parse::<u32>().ok())
    else {
        return Overwrite::Unknown;
    };
    if count == 0 {
        return Overwrite::Nothing;
    }
    let (authors, capped) = range_authors(cwd, src, remote_ref);
    Overwrite::Discards { count, authors, capped }
}

/// Distinct author names of the commits a force would discard (`base..tip`),
/// read-only + bounded. Deduped in first-seen order, card-safe names only,
/// capped so the prose stays short. `capped` = more distinct authors than shown.
fn range_authors(cwd: &Path, base: &str, tip: &str) -> (Vec<String>, bool) {
    let range = format!("{base}..{tip}");
    let Some(out) = run_git(cwd, &["log", "--format=%an", &range], GIT_TIMEOUT) else {
        return (Vec::new(), false);
    };
    let mut seen: Vec<String> = Vec::new();
    for name in out.lines().map(str::trim).filter(|s| !s.is_empty()) {
        if !author_is_card_safe(name) {
            continue;
        }
        if !seen.iter().any(|n| n == name) {
            seen.push(name.to_string());
        }
    }
    let capped = seen.len() > FORCE_MAX_AUTHORS;
    seen.truncate(FORCE_MAX_AUTHORS);
    (seen, capped)
}

/// Whether an author name is safe to interpolate into card prose. Real names
/// carry spaces and accents (allowed); a control char, quote, backslash, or
/// newline would break the prose or smuggle structure, so such a name is
/// dropped (the count still stands; only the WHO is withheld). A COMMA is also
/// rejected: `describe_authors` joins names with commas, so a "Last, First" name
/// would read ambiguously as two authors — drop it rather than mislead (nit 2).
fn author_is_card_safe(name: &str) -> bool {
    !name.is_empty()
        && name.len() <= 80
        && !name.contains(|c: char| c.is_control() || matches!(c, '"' | '\\' | '\n' | '\r' | ','))
}

// ── Prose ────────────────────────────────────────────────────────────────────

/// The DISPLAY branch for a force push: the command's explicit target
/// (`refs/heads/` stripped), else the probed current branch, else `None` when
/// the refspec was suspect / no branch could be read. NEVER a token scraped from
/// surrounding text.
pub(crate) fn force_display_branch(view: &PushStakes<'_>) -> Option<String> {
    let push = view.push;
    if push.refspec_suspect {
        return None;
    }
    if let Some(b) = push.explicit_branch.as_deref() {
        return Some(short_branch_ref(b));
    }
    // No explicit target → the current branch, if the routing probe read it.
    view.probe.map(|pr| pr.current_branch.clone())
}

/// The plain-English resolved ACTION for a force push — NAMES the branch (from
/// the command) and the repo (from the probe) whenever they are known, never the
/// generic "a branch on the code server" when the refspec is right there. The
/// incident's exact failure.
pub(crate) fn force_push_resolved_action(view: &PushStakes<'_>) -> String {
    let branch = force_display_branch(view);
    let repo = view.force_facts.as_ref().and_then(|f| f.repo.clone());
    match (branch, repo) {
        (Some(b), Some(r)) => format!("Force-update the branch \"{b}\" in {r}"),
        (Some(b), None) => format!("Force-update the branch \"{b}\" on the code server"),
        (None, Some(r)) => format!("Force-update a branch in {r}"),
        (None, None) => "Force-update a branch on the code server".to_string(),
    }
}

/// The concrete-stakes line for a force push. ALWAYS states the branch + remote
/// extracted from the COMMAND (even when the routing probe bailed on a detached
/// HEAD / worktree — the incident), names the repo + what would be overwritten
/// when the read-only probe could read them, and states honest uncertainty for
/// anything it could not — never the bare "could not be determined" fog.
pub(crate) fn force_push_stakes_line(view: &PushStakes<'_>, bucket: PreJudgeBucket) -> String {
    let push = view.push;
    let branch = force_display_branch(view);
    let remote = push.remote_arg.as_deref().unwrap_or("origin");
    let repo = view.force_facts.as_ref().and_then(|f| f.repo.as_deref());

    // CONFIRMED CATASTROPHE (positively the default/main/master branch, or the
    // literal-`main` T2). Wording unchanged in spirit; now also names the
    // branch + remote when the repo could not be read (e.g. `git push -f origin
    // main` in a non-repo dir), instead of the old probe-None fog.
    if bucket == PreJudgeBucket::AutoDecline {
        let b = branch.as_deref().unwrap_or("the main branch");
        return match repo {
            Some(r) => format!(
                "Repository \"{r}\", branch \"{b}\" (the project's main branch): forcing this replaces the server's history and could permanently erase commits that are saved nowhere else."
            ),
            None => format!(
                "Branch \"{b}\" (the project's main branch) on remote \"{remote}\": forcing this replaces the server's history and could permanently erase commits that are saved nowhere else."
            ),
        };
    }

    // PROVABLY-SAFE clean fast-forward with lease of a non-default branch — the
    // one force-push auto-approve. `decide_bucket` guarantees the routing probe
    // succeeded here, so its ahead-of-server figure is a valid claim.
    if bucket == PreJudgeBucket::AutoApprove {
        if let Some(probe) = view.probe {
            let b = branch.as_deref().unwrap_or(&probe.current_branch);
            let repo_disp = repo.unwrap_or(&probe.repo);
            return format!(
                "Repository \"{repo_disp}\", branch \"{b}\": {ahead} of your commits would replace the server copy. Nothing on the server would be lost (it is fully contained in your copy).",
                ahead = probe.ahead
            );
        }
    }

    // NEEDS-JUDGEMENT (the incident + most force pushes). Lead with the concrete
    // target from the command — never lost — then the overwrite facts + lease.
    let target = match (repo, &branch) {
        (Some(r), Some(b)) => format!("Repository \"{r}\", branch \"{b}\""),
        (Some(r), None) => format!("Repository \"{r}\""),
        (None, Some(b)) => format!("Branch \"{b}\" on remote \"{remote}\""),
        (None, None) => format!("A branch on remote \"{remote}\""),
    };
    let effect = match view.force_facts.as_ref().map(|f| &f.overwrite) {
        Some(Overwrite::Discards { count, authors, capped }) => {
            let who = describe_authors(authors, *capped);
            // The count is measured against the LOCAL remote-tracking ref, which
            // is only as fresh as the last fetch — state that honestly (fail
            // scary, never falsely-safe): the true server state may hold more.
            format!(
                "forcing this would replace the server's history and discard {count} commit(s) that, as of your last sync with the server, are on the server but not in your copy{who}."
            )
        }
        // "Nothing to lose" is only true as of the last sync; a newer server-only
        // commit this copy has not fetched could still be discarded, so the
        // reassurance is scoped honestly to the last sync (never an absolute claim).
        Some(Overwrite::Nothing) => "forcing this replaces the server's copy with yours; as of your last sync with the server, its version is already contained in your copy, so no server-only commits would be lost.".to_string(),
        Some(Overwrite::NewOrUnfetched) => "forcing this overwrites the branch on the server; your copy has no record of the server's version of it, so whether any server-only work would be lost could not be confirmed.".to_string(),
        Some(Overwrite::Unknown) | None => "forcing this overwrites the branch on the server; whether any server-only commits would be lost could not be confirmed.".to_string(),
    };
    let lease_note = if push.lease {
        " This is a safer, lease-protected force: the server refuses the push if it holds changes your copy has not seen, so it will not silently clobber a teammate's work."
    } else {
        ""
    };
    // When the repo/folder itself could not be read, say so plainly — while
    // still having stated the branch + remote above (never "could not be
    // determined" alone).
    let folder_note = if view.force_facts.is_none() {
        " The exact folder this runs in could not be confirmed."
    } else {
        ""
    };
    format!("{target}: {effect}{lease_note}{folder_note} It needs a closer look before it runs.")
}

/// Render a capped author list as "written by A, B and C" / "… and others".
fn describe_authors(authors: &[String], capped: bool) -> String {
    if authors.is_empty() {
        return String::new();
    }
    let list = if authors.len() == 1 {
        authors[0].clone()
    } else {
        let (last, rest) = authors.split_last().unwrap();
        format!("{} and {last}", rest.join(", "))
    };
    if capped {
        format!(", written by {list} and others")
    } else {
        format!(", written by {list}")
    }
}
