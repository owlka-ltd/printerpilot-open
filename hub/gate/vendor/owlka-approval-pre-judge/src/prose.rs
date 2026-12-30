//! Split out of the pre-judge monolith (pure code movement, no behaviour
//! change). See `lib.rs` for the service overview.

use owlka_approval_contract::{ActionContext, PreJudgeBucket};

use super::*;

// ── Plain-English action + stakes (NEVER the raw command) ────────────────────

pub(crate) fn resolve_action(
    ctx: &ActionContext,
    verdict: &owlka_classifier::classifier::Verdict,
    push_view: Option<&PushStakes<'_>>,
    merge: Option<MergeKind>,
    local_git_only: bool,
    pipe: Option<&PipeToShellFacts>,
    restore: Option<&RestoreStakes<'_>>,
    delete: Option<&DeleteStakes<'_>>,
    script_write: Option<&ScriptWrite>,
    gh_branch_delete: Option<&BranchDeleteProbe>,
    scary_hint: Option<&str>,
) -> String {
    let push = push_view.map(|v| v.push);
    // Pipe-to-shell FIRST (before the push branch): when a compound carries both
    // a download-and-run and a routine git op, the action label must lead with
    // the higher-consequence half — a benign "Send your saved work" headline on
    // a pipe-to-shell card would be the J-8 masking bug class in reverse.
    if let Some(p) = pipe {
        return pipe_resolved_action(p);
    }
    // A FORCE/DELETE push outranks a rewind for the headline (both destructive;
    // the server-side rewrite is the wider blast radius); a rewind outranks a
    // PLAIN (additive) push — a benign "Send your saved work" headline must not
    // mask a hard reset in the same compound (the J-8 masking class). The
    // stakes line names BOTH halves either way (see `concrete_stakes`).
    if let Some(view) = push_view {
        let p = view.push;
        if p.delete {
            // With computed branch-delete facts, NAME the branch (and say
            // "already-merged" only when proven). Without them, the honest
            // generic.
            if let Some(bd) = view.branch_delete {
                return branch_delete_resolved_action(bd);
            }
            return "Remove a branch from the code server".to_string();
        }
        if p.force {
            // NAME the branch (from the command) + repo (from the probe) — the
            // incident's card lost both to a generic headline (force_push.rs).
            return force_push_resolved_action(view);
        }
    }
    // A local-file DELETE (`rm`) outranks a rewind and a plain push for the
    // headline: destroying files on disk is the higher-consequence half (GC-8 —
    // the delete class must NAME its target, never repeat the class label). The
    // stakes line names every half (see `concrete_stakes`).
    if let Some(view) = delete {
        return delete_resolved_action(view);
    }
    if let Some(view) = restore {
        return restore_resolved_action(view);
    }
    if push.is_some() {
        return "Send your saved work to the code server".to_string();
    }
    // A local-only git step (add/commit/status/… with no push anywhere) must
    // NEVER be described as sending anything to a server (J-8 audit: a local
    // `git add + commit` was carded as a server push).
    if local_git_only {
        return "Save a checkpoint of this project's changes on this computer".to_string();
    }
    if let Some(kind) = merge {
        return match kind {
            MergeKind::GhPr => "Merge a pull request into the project's main branch".to_string(),
            MergeKind::GitMerge => "Merge changes into the current branch".to_string(),
        };
    }
    // The gh-api remote-branch delete (no push view) with computed facts.
    if let Some(bd) = gh_branch_delete {
        return branch_delete_resolved_action(bd);
    }
    // A SCRIPT WRITE (the write-vs-execute distinction): the action is the WRITE, never the deletes
    // inside the saved text. Every EXECUTED half above (a real delete / rewind / push / merge in the same
    // compound) outranks it for the headline — matching `concrete_stakes`, which appends the
    // write-and-its-contents line in those cases.
    if let Some(sw) = script_write {
        return script_write_resolved_action(sw);
    }
    match ctx.tool.as_str() {
        "Read" | "Glob" | "Grep" | "NotebookRead" => "Look at files on your computer".to_string(),
        "Edit" | "Write" | "MultiEdit" | "NotebookEdit" => resolve_edit_action(ctx),
        "Agent" | "Task" => "Start a helper to work on this".to_string(),
        "WebFetch" | "WebSearch" => "Look something up online".to_string(),
        // FIX-2: a generic Bash action must NOT collapse to the banned generic "Run a command on your Mac".
        // The classifier already authored a grandma-grade plain-English reason for a judged command (NEVER
        // the raw command); use its headline clause as the concrete action. Only when there is genuinely no
        // reason do we fall to a tool-level phrase that is still NOT the banned generic stand-in.
        "Bash" => {
            let head = reason_headline(&verdict.reason);
            if !head.is_empty() && !looks_like_jargon(&head) {
                return head;
            }
            // A jargon/empty reason ("ambiguous Bash — reviewer judgement
            // required (class I)") must not reach a card — but the demoted
            // COMMAND-FAMILY hint (J-2) often carries a grandma-grade sentence
            // for exactly this command ("Publish this project's package
            // publicly on the internet — …"). Use its headline before falling
            // to the generic phrase (P1 2b: `npm publish` had NO describable
            // prose anywhere and carded pure-generic).
            if let Some(hint) = scary_hint {
                let hint_head = reason_headline(hint);
                if !hint_head.is_empty() && !looks_like_jargon(&hint_head) {
                    return hint_head;
                }
            }
            GENERIC_BASH_ACTION.to_string()
        }
        other => format!("Use the {other} tool"),
    }
}

/// True when a classifier reason clause reads as internal JARGON rather than a
/// grandma-grade action — the judge-eligible reasons often lead with an internal
/// label ("ambiguous Bash — reviewer judgement required (class I)", "external
/// effect — …", "tool with possible side effect: Bash"). Such a clause must NOT
/// become a card headline / stakes line; the caller falls back to a clean phrase.
pub(crate) fn looks_like_jargon(s: &str) -> bool {
    let low = s.to_lowercase();
    [
        "reviewer",
        "judge",
        "ambiguous",
        "class ",
        "(class",
        "side effect",
        "external effect",
        "tier",
        " t3",
        " t4",
    ]
    .iter()
    .any(|j| low.contains(j))
}

/// The plain-English action for an Edit/Write — names the FILE when its basename
/// can be read from the tool input (NEVER the absolute path). Falls back to the
/// generic project-file phrase when no file path is present.
pub(crate) fn resolve_edit_action(ctx: &ActionContext) -> String {
    let file = ctx
        .tool_input
        .get("file_path")
        .or_else(|| ctx.tool_input.get("path"))
        .or_else(|| ctx.tool_input.get("notebook_path"))
        .and_then(|v| v.as_str())
        .map(basename)
        .filter(|s| !s.is_empty());
    match file {
        Some(name) => format!("Change the file \"{name}\" in this project"),
        None => "Change a file in this project".to_string(),
    }
}

/// The HEADLINE clause of a classifier reason — the part before an em-dash / " - "
/// (the reason often reads "ACTION — consequence"). Used as a concrete action
/// label. Plain English by construction (the classifier never emits a raw command
/// here). Returns "" when the reason is empty.
pub(crate) fn reason_headline(reason: &str) -> String {
    let r = reason.trim();
    if r.is_empty() {
        return String::new();
    }
    let head = r
        .split(" \u{2014} ")
        .next()
        .unwrap_or(r)
        .split(" - ")
        .next()
        .unwrap_or(r)
        .trim();
    head.to_string()
}

/// The computed-facts view of ONE parsed push, for the stakes line: the parse,
/// the (effective-directory) probe, the COMPUTED to-send count against the
/// actual target branch, and how many FURTHER push segments the same command
/// carries (a compound can push more than one repo — the stakes must say so
/// rather than silently describe only the first).
pub(crate) struct PushStakes<'a> {
    pub(crate) push: &'a GitPush,
    pub(crate) probe: Option<&'a GitProbe>,
    pub(crate) send: SendCount,
    /// Force-push computed facts (repo + what-would-be-overwritten), present for
    /// a force push. Independent of `probe` so the force stakes hold even when
    /// the routing probe bailed (detached HEAD / worktree — the incident).
    pub(crate) force_facts: Option<ForcePushFacts>,
    pub(crate) extra_pushes: usize,
    /// Remote-branch-delete computed facts (merged-into / tip sha / unmerged
    /// count), present for a clean delete push. Independent of `probe` (the
    /// routing probe needs a current branch; the delete probe does not), so
    /// the delete stakes hold even on a detached HEAD.
    pub(crate) branch_delete: Option<&'a BranchDeleteProbe>,
}

pub(crate) fn concrete_stakes(
    ctx: &ActionContext,
    verdict: &owlka_classifier::classifier::Verdict,
    push_view: Option<&PushStakes<'_>>,
    bucket: PreJudgeBucket,
    merge: Option<MergeKind>,
    local_git_only: bool,
    pipe: Option<&PipeToShellFacts>,
    restore_view: Option<&RestoreStakes<'_>>,
    delete_view: Option<&DeleteStakes<'_>>,
    script_write: Option<&ScriptWrite>,
    gh_branch_delete: Option<&BranchDeleteProbe>,
    scary_hint: Option<&str>,
) -> String {
    // Pipe-to-shell stakes FIRST (see the matching note in `resolve_action`): the download-and-run half
    // of a compound is the fact the reader must see, never hidden behind a benign push description. A
    // push in the SAME compound is NOT flattened to the generic extra-steps clause: its own computed
    // facts are appended, so a dangerous git half (e.g. a force-push) is still named — a severity MERGE,
    // not a one-off precedence (review finding, the J-8 multi-push principle).
    if let Some(p) = pipe {
        let mut line = pipe_stakes_line(p);
        if let Some(view) = push_view {
            line.push_str(&format!(
                " The same command also includes a git step: {}",
                push_stakes_line(view, bucket)
            ));
        }
        if let Some(rv) = restore_view {
            line.push_str(&format!(
                " The same command also includes a rewind step: {}",
                restore_stakes_line(rv)
            ));
        }
        if let Some(dv) = delete_view {
            line.push_str(&format!(
                " The same command also includes a delete step: {}",
                delete_stakes_line(dv)
            ));
        }
        if let Some(sw) = script_write {
            line.push_str(&format!(
                " The same command also writes a file: {}",
                script_write_stakes_line(sw)
            ));
        }
        return line;
    }
    // DELETE (`rm`) leads over a push / rewind in the same compound (destroying
    // files on disk is the higher-consequence half — GC-8); the other halves'
    // own computed lines are APPENDED, never flattened away (the J-8 multi-op
    // principle shared with the pipe/push/rewind blocks).
    if let Some(dv) = delete_view {
        let mut line = delete_stakes_line(dv);
        if let Some(rv) = restore_view {
            line.push_str(&format!(
                " The same command also includes a rewind step: {}",
                restore_stakes_line(rv)
            ));
        }
        if let Some(view) = push_view {
            line.push_str(&format!(
                " The same command also includes a git step: {}",
                push_stakes_line(view, bucket)
            ));
        }
        if let Some(sw) = script_write {
            line.push_str(&format!(
                " The same command also writes a file: {}",
                script_write_stakes_line(sw)
            ));
        }
        return line;
    }
    // SCRIPT-WRITE suffix: when an EXECUTED half (rewind / push / merge) leads the stakes, the
    // write-and-its-contents line is APPENDED so the saved script's delete targets are still named (the
    // J-8 multi-op principle). The write LEADS only when nothing executed outranks it — the dedicated
    // branch below the push/rewind match.
    let script_suffix = script_write
        .map(|sw| {
            format!(
                " The same command also writes a file: {}",
                script_write_stakes_line(sw)
            )
        })
        .unwrap_or_default();
    if let Some(kind) = merge {
        return match kind {
            MergeKind::GhPr => format!("This combines an approved pull request into the project's main branch on the server. It can be undone by reverting the merge.{script_suffix}"),
            MergeKind::GitMerge => format!("This combines changes into your current branch. It can be undone by reverting the merge.{script_suffix}"),
        };
    }
    // The gh-api remote-branch delete (no push view): computed branch-delete
    // facts lead the stakes (merged verdict / concrete unmerged count / honest
    // uncertainty), never the classifier's generic class label.
    if let Some(bd) = gh_branch_delete {
        return format!("{}{script_suffix}", branch_delete_stakes_line(bd));
    }
    // Push + rewind severity merge (same principle as pipe+push above): the
    // leader is the destructive half — a force/delete push leads a rewind; a
    // rewind leads a PLAIN (additive) push — and the other half's own computed
    // line is APPENDED, never flattened away.
    match (push_view, restore_view) {
        (Some(view), Some(rv)) if view.push.force || view.push.delete => {
            let mut line = push_stakes_line(view, bucket);
            if view.extra_pushes > 0 {
                line.push_str(&format!(
                    " This command also contains {n} further push step(s); the figures above cover only the first.",
                    n = view.extra_pushes
                ));
            }
            line.push_str(&format!(
                " The same command also includes a rewind step: {}",
                restore_stakes_line(rv)
            ));
            line.push_str(&script_suffix);
            return line;
        }
        (Some(view), Some(rv)) => {
            let mut line = restore_stakes_line(rv);
            line.push_str(&format!(
                " The same command also includes a git send step: {}",
                push_stakes_line(view, bucket)
            ));
            line.push_str(&script_suffix);
            return line;
        }
        (Some(view), None) => {
            let mut line = push_stakes_line(view, bucket);
            if view.extra_pushes > 0 {
                line.push_str(&format!(
                    " This command also contains {n} further push step(s); the figures above cover only the first.",
                    n = view.extra_pushes
                ));
            }
            line.push_str(&script_suffix);
            return line;
        }
        (None, Some(rv)) => return format!("{}{script_suffix}", restore_stakes_line(rv)),
        (None, None) => {}
    }
    // SCRIPT WRITE (the write-vs-execute distinction): nothing executed outranks it, so the write LEADS.
    // No delete is happening — this step saves script TEXT; the stakes say so plainly and NAME every
    // literal delete target the saved text would remove IF LATER RUN, with in-script variables resolved
    // and honest uncertainty for dynamic targets.
    if let Some(sw) = script_write {
        return script_write_stakes_line(sw);
    }
    // A local-only git step (add/commit/status/… — no push, no network op
    // anywhere in the command). It must carry a LOCAL stake and never a server
    // claim (J-8 audit: a local `git add + commit` was described as a push).
    if local_git_only {
        return "This saves or inspects work only inside this project's folder on this computer (a local git step). Nothing is sent to any server or other computer.".to_string();
    }

    // Non-git: use the classifier's reason as the concrete stakes WHEN it is
    // grandma-grade; a jargon-leading reason ("ambiguous Bash — reviewer
    // judgement required", "tool with possible side effect: …") must NOT reach a
    // card, so fall back to a clean plain-English line instead.
    //
    // BUG 2 SELF-CONSISTENCY: the stakes must describe the SAME action the headline + badge are built
    // from — never a different, scarier segment. `verdict` here is the WHOLE-command classification, so
    // for an AutoApprove (Safe/reversible) action its reason can only ever be benign; if it nonetheless
    // reads as catastrophe-class prose ("permanently delete … cannot be recovered, not even from Trash"),
    // it describes a different effect than the Safe action the card is about (a record/segment cross),
    // and a Safe card must never carry disk-wipe stakes. Drop to the neutral, accurate line.
    let _ = ctx;
    let reason = verdict.reason.trim();
    let safe_action = bucket == PreJudgeBucket::AutoApprove;
    if !reason.is_empty() && !looks_like_jargon(reason) && !(safe_action && is_catastrophe_prose(reason)) {
        return reason.to_string();
    }
    // Jargon reason → try the command-family hint's grandma-grade sentence
    // before the generic line (P1 2b — see the matching note in
    // `resolve_action`). Never for a Safe action carrying catastrophe prose.
    if let Some(hint) = scary_hint {
        if !hint.trim().is_empty()
            && !looks_like_jargon(hint)
            && !(safe_action && is_catastrophe_prose(hint))
        {
            return hint.trim().to_string();
        }
    }
    GENERIC_BASH_STAKES.to_string()
}

/// The last-resort generic Bash phrases (shared consts so the per-clause
/// compound upgrade can RECOGNISE the generic fallback without string drift).
pub(crate) const GENERIC_BASH_ACTION: &str = "Run a step on your computer for this task";
pub(crate) const GENERIC_BASH_STAKES: &str =
    "This runs a step on your computer as part of the task you set; its exact effect needs a closer look.";

/// The stakes line for ONE push. Every figure here is COMPUTED from read-only
/// git run in the push's EFFECTIVE directory — never parsed out of surrounding
/// command text — and every figure that could not be computed is stated as
/// unknown, never invented (spec Card-content contract: COMPUTED concrete
/// stakes; fiction in the scary direction is the worst failure mode).
pub(crate) fn push_stakes_line(view: &PushStakes<'_>, bucket: PreJudgeBucket) -> String {
    let push = view.push;
    // FORCE push: handled by its OWN computed facts (force_push.rs) — this must
    // come BEFORE the probe-None fog guard below, because the routing probe
    // bails on a detached HEAD / worktree (the incident), yet the branch +
    // remote are in the command and the overwrite is measured against the
    // target ref directly. Never again "could not be determined" for a force
    // push whose refspec names the branch.
    if push.force {
        return force_push_stakes_line(view, bucket);
    }
    // DELETE with computed branch-delete facts: like the force arm, this comes
    // BEFORE the probe-None fog guard — the delete probe never needs the
    // current branch, so its facts hold even when the routing probe bailed
    // (detached HEAD / worktree). The line replaces the generic "any commits
    // that exist only on that branch" hedge with the merged verdict or the
    // concrete unmerged count whenever they were computable.
    if push.delete {
        if let Some(bd) = view.branch_delete {
            return branch_delete_stakes_line(bd);
        }
    }
    let Some(probe) = view.probe else {
        return "The exact folder and repository this git command targets could not be determined, so its effect on your work cannot be confirmed. It needs a closer look before it runs.".to_string();
    };
    let repo = &probe.repo;
    // The branch NAME shown on a card is either the git-validated explicit
    // target or the probed current branch — never a token scraped from
    // surrounding text (the audit's "(why" / "rejection" / "carded" garbage).
    let branch: Option<&str> = if push.refspec_suspect {
        None
    } else {
        Some(
            push.explicit_branch
                .as_deref()
                .unwrap_or(&probe.current_branch),
        )
    };
    if push.delete {
        // No "local copies are kept" reassurance: whether the deleted branch's commits exist locally is NOT
        // verified here, and an unverified reassurance is fiction in the reassuring direction (triple-review
        // finding).
        return match branch {
            Some(b) => format!(
                "Repository \"{repo}\": removes the branch \"{b}\" from the server. Any commits that exist only on that server branch would no longer be available there."
            ),
            None => format!(
                "Repository \"{repo}\": removes one or more branches from the server, but exactly which could not be read from this command. It needs a closer look before it runs."
            ),
        };
    }
    // (A force push is handled by `force_push_stakes_line` above, before the probe-None guard — its facts
    // do not depend on the routing probe.) Plain (non-force, non-delete) push: additive by construction —
    // git refuses a non-fast-forward, so nothing already on the server is overwritten. An UNPARSED target
    // gets NO additive reassurance: the unreadable refspec could be a quoted delete/force form the
    // parsers refused, so the stakes state only the uncertainty (and the writer's recommendation stays
    // cautious — no "only adds" reversible cue; triple-review).
    let Some(b) = branch else {
        return format!(
            "Repository \"{repo}\": pushes to the server, but the exact target could not be read from this command, so its effect there cannot be confirmed. It needs a closer look before it runs."
        );
    };
    match view.send {
        SendCount::Known(0) => format!(
            "Repository \"{repo}\", branch \"{b}\": nothing new to send — the server already has this work, so this step would change nothing there. Existing server work is kept (this only adds)."
        ),
        SendCount::Known(n) => format!(
            "Repository \"{repo}\", branch \"{b}\": sends {n} commit(s) to the server. Existing server work is kept (this only adds)."
        ),
        SendCount::NewBranchOnServer => format!(
            "Repository \"{repo}\": creates the new branch \"{b}\" on the server and sends its commits there. Existing server work is untouched (this only adds)."
        ),
        SendCount::Unknown => format!(
            "Repository \"{repo}\", branch \"{b}\": sends your local commits to the server; exactly how many could not be confirmed. A plain push only adds — it cannot overwrite existing server work."
        ),
    }
}

/// True iff a classifier reason reads as CATASTROPHE-class — irreversible severe
/// harm (disk-wipe / shred / "cannot be recovered, not even from Trash" /
/// "permanently erase"). A Safe/AutoApprove action's stakes must never read this
/// way; if they do, the reason describes a different segment than the action the
/// card is about. Narrow (distinctive phrases only) so it never trips on a
/// legitimate dangerous action's own prose.
pub(crate) fn is_catastrophe_prose(s: &str) -> bool {
    let low = s.to_lowercase();
    low.contains("not even from trash")
        || low.contains("cannot be recovered")
        || (low.contains("permanently")
            && (low.contains("delete") || low.contains("destroy") || low.contains("erase")))
}
