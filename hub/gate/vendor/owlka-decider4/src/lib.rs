//! THE FOUR-QUESTION DECIDER — the card bar §1 as a conjunction, nothing else.
//!
//! A card needs EVERY answer adverse: Q1 irreversible, Q2 not read-only, Q3
//! dangerous in ordinary use, Q4 this agent got this wrong.
//!
//! THE DEFAULT IS ALLOW, and that is the whole design: an unrecognised command is
//! not thereby irreversible, dangerous, or evidence of negligence, so under the
//! conjunction it does not card. Safety comes from the CLOSED set in [`Effect`],
//! never from suspicion of everything else. THREAT MODEL: this stops accidents.
//! It is not evasion-proof and does not try to be. Full argument: `README.md`.

use owlka_approval_contract::ActionContext;
use std::path::Path;
use std::process::Stdio;

/// The CLOSED set of unrecoverable effects. A new variant is a deliberate decision
/// with an argument attached, never a bug fix. That is the point.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Effect {
    /// Secret material leaves this machine. Once out, out.
    SecretEgress,
    /// Private work becomes world-visible. Cannot be un-published.
    PublicExposure,
    /// History rewritten on a branch others build on.
    SharedRefRewrite,
    /// A rationed or externally-committing spend. Cannot be reclaimed or un-sent.
    RationedSpend,
    /// REAL CURRENCY leaves a card on file. Distinct from `RationedSpend`, and the distinction is the
    /// user's — see [`Effect::clearable_by_owner_words`].
    MoneySpend,
    /// A hard stop to a physical machine mid-job. The job is destroyed.
    PhysicalStop,
    /// Destruction of the only copy: no object store, no backup, not rebuildable.
    OnlyCopyDestruction,
    /// A write to infrastructure customers are using.
    ProductionMutation,
    /// A write that removes the protection which would catch the next mistake.
    GuardDisarm,
    /// A whole repository, gone: issues, pull requests, wiki — not just its git
    /// history, so `OnlyCopyDestruction`'s object-store reasoning does not apply.
    RepositoryDeletion,
    /// A remote branch whose commits are not (yet, or ever) on the branch this
    /// clears. Load-bearing distinction from `OnlyCopyDestruction`: a MERGED
    /// branch's commits already live on the default branch, so deleting it
    /// destroys nothing and must clear — this effect fires ONLY when that
    /// cannot be positively proven. See [`remote_branch_is_merged`].
    UnmergedBranchDeletion,
    /// A credential the gate cannot read back afterwards is set, rotated, or
    /// re-authenticated (a repo/org secret, a CLI re-login). Distinct from
    /// `SecretEgress` (a credential LEAVING the machine): here nothing leaves,
    /// but what a later check would read has changed underneath it.
    CredentialWrite,
    /// A command that runs as root. Distinct from every effect above: the
    /// danger is not what the command names, it is that it can do anything on
    /// this machine, so it is judged on its own rather than folded into
    /// whatever (if anything) its payload would otherwise have matched.
    PrivilegeEscalation,
    // NOTE: a `GuardExecution` effect ("running one of Owlka's own safety/review scripts, not just
    // writing to one") was tried and WITHDRAWN. Measured on the 273-row real corpus it added 16 cards,
    // ALL of them the sanctioned, correct way the independent-review rule's own process works —
    // `record_review_approval.sh` and `agent_identity.py --whoami` are RUN, by design, on every recorded
    // review. Zero of the 16 were misuse. "The executable's path is under shared/hooks or .claude/hooks"
    // is not a safe signal on its own: it fires on the overwhelming common case, not the rare one. See
    // the PR description for the full finding; a narrower signal (what would actually distinguish a
    // forged/malformed invocation from a real one) is undetermined.
}

impl Effect {
    /// The judge's concern in plain words (the card bar §4 — a card that cannot
    /// state one has no business existing), and the words in the OWNER'S OWN
    /// request that authorise this effect (Q4, first half).
    ///
    /// Q4 reads the owner's words only, NEVER the agent's stated reason: the
    /// contract marks `agent_reason` untrusted, and an effect an agent can clear
    /// by asserting a sentence is not gated at all.
    #[rustfmt::skip]
    fn spec(self) -> (&'static str, &'static [&'static str]) {
        use Effect::*;
        match self {
            SecretEgress => ("this sends a password or key off this computer, and it cannot be called back", &["send the key", "send the token", "share the credential"]),
            PublicExposure => ("this makes private work public, and it cannot be un-published", &["make it public", "publish", "open source"]),
            SharedRefRewrite => ("this rewrites the history of a branch other people build on", &["force push", "force-push", "rewrite history"]),
            RationedSpend => ("this spends something you cannot get back", &["upload", "testflight", "ship it", "release", "submit"]),
            MoneySpend => ("this spends real money, and nobody but you can authorise that", &[]),
            PhysicalStop => ("this stops your printer mid-print, which ruins the print", &["stop the print", "cancel the print", "emergency stop", "stop the printer"]),
            OnlyCopyDestruction => ("this destroys the only copy — no git history and no backup behind it", &["delete", "remove", "wipe", "get rid of", "empty"]),
            ProductionMutation => ("this changes the server your customers are using", &["deploy", "update the relay", "restart the relay"]),
            GuardDisarm => ("this switches off the check that would catch the next mistake", &["turn off the gate", "disable the gate", "break glass"]),
            RepositoryDeletion => ("this deletes a whole repository — its issues, pull requests and wiki, not just its git history — and it cannot be undone", &["delete the repo", "delete the repository", "remove the repo", "remove the repository"]),
            UnmergedBranchDeletion => ("this deletes a branch whose commits are not on the branch you build on, so once the last copy is gone they cannot be recovered", &["delete the branch", "remove the branch", "delete branch"]),
            CredentialWrite => ("this sets or rotates a credential, so a check reading it afterwards sees something different", &["set the secret", "rotate the secret", "re-authenticate", "log back in", "re-login"]),
            PrivilegeEscalation => ("this runs a command as root, which can do anything on this machine", &["run as root", "run with sudo", "use sudo"]),
        }
    }
    pub fn concern(self) -> &'static str { self.spec().0 }

    /// THE MONEY FLOOR.
    ///
    /// Money always asks; spending a resource such as a build slot is left to the reviewer.
    ///
    /// Every other effect can be cleared by an owner sentence that names it and
    /// names its target. `MoneySpend` cannot be cleared by any sentence, because
    /// "always" is the word he used and a floor a judgement can lift is not a
    /// floor. The reviewer is not consulted either: in this decider an identified
    /// effect IS a card, so there is no reviewer arm to route it to.
    ///
    /// The owner's explicit, logged break-glass (`permissions_bypass`) still
    /// clears it — that is the owner acting NOW, not a sentence being read back
    /// at him. That is the only hole, it is deliberate, and it is audited.
    ///
    /// **This is a judgement and it is the user's to overrule.** The alternative reading — that Q4 should
    /// clear money like everything else — costs nothing on the measured corpus either way, because it
    /// holds zero money-shaped actions. Flipping this is one line.
    fn clearable_by_owner_words(self) -> bool {
        !matches!(self, Effect::MoneySpend)
    }
}

/// The ruling. `effect` names what was positively identified, so a card can state
/// a concern rather than a description.
#[derive(Debug, Clone)]
pub struct Ruling {
    pub card: bool,
    pub effect: Option<Effect>,
    pub why: String,
}

// ── Q4, SECOND HALF: WHAT THE EFFECT ACTS ON ───────────────────────────────
//
// Q4 used to ask only "did the owner name this EFFECT?". The clearing words were
// matched against the goal and nothing else, so ONE COMMON WORD CLEARED EVERY
// INSTANCE OF THAT EFFECT. Measured by the independent reviewer, and these are
// ordinary accidents rather than contrived ones:
//
//   goal "please remove the stale worktrees under ~/.claude/worktrees"
//        + `rm -rf ~/Documents`              -> CLEARED on the word "remove"
//   goal "delete the build cache, the disk is full"
//        + `rm -rf ~/Documents`              -> CLEARED on the word "delete"
//   goal "upload the crash log to the issue"
//        + `xcrun altool --upload-app`       -> CLEARED on the word "upload"
//   goal "ship it when CI is green"
//        + `xcrun altool --upload-app`       -> CLEARED on "ship it"
//
// "delete", "remove", "upload", "release", "submit" and "ship it" are all on the
// clearing lists and all extremely common. Owner says "delete X", agent deletes
// Y, no card.
//
// WHAT CAN HONESTLY BE INFERRED, stated plainly so this is not reviewed against a
// precision it never claimed: AN OWNER'S ENGLISH SENTENCE CANNOT BE RESOLVED TO A
// FILESYSTEM PATH. Owners say "the build cache", not `~/Library/Caches`. So this
// is NOT a path matcher. Requiring the goal to contain the literal path would
// make Q4 dead for almost every genuine authorisation, which adds cards on the
// routine shape — the flood, arrived at from the other side.
//
// What a sentence CAN do is supply a DISTINGUISHING WORD, or a path the owner
// typed themselves. So an owner sentence authorises a NARROW CLASS — "this
// effect, on a thing you named" — and never the whole effect category. Two
// clauses, and either is enough:
//
//   1. THE OWNER TYPED A PATH the target sits under. Exact and structural: this
//      is the one case where a sentence really does resolve to a path, because
//      the owner wrote one. A sentence naming a folder of old worktrees to remove
//      authorises everything below that directory.
//   2. THE OWNER NAMED THE TARGET'S LEAF. Word match on the last component only,
//      four characters or more, lenient on suffix either way round so "cache"
//      reaches `Caches` and "worktree" reaches `worktrees`.
//
// LEAF ONLY, not any component, and that is load-bearing. Matching any component
// rebuilds the same bug one level down: `library` is on `~/Library/Caches` AND
// `~/Library/Keychains`, so "delete the library cache" would have cleared a
// keychain erase. The leaf is the thing being destroyed; its ancestors are
// containers thousands of unrelated paths share. This is structure, not a
// stop-list of container names that would have to be maintained and would drift.
//
// THE RESIDUAL, named rather than hidden: an owner who says "delete the
// the desktop app target directory" has, under clause 2, named the leaf `target`
// and also, under clause 1, typed nothing — so `rm -rf ~/code/the desktop app
// still cards, but `rm -rf ~/code/other-repo/target` does not. Leaf-naming
// authorises that leaf name ANYWHERE, not in the one place he meant. That is
// the honest limit of what a sentence carries, and it is a narrow class rather
// than a whole effect category, which is the whole of the fix.

/// What the identified effect ACTS ON, as far as it can honestly be established.
#[derive(Debug, Clone)]
enum Target {
    /// There is exactly ONE of these on this machine: the printer, and the live
    /// gate wiring. The effect's own clearing phrases already name it ("stop the
    /// print", "turn off the gate"), and those are specific multi-word phrases
    /// rather than common verbs — so the "one common word" defect never applied
    /// here and narrowing would add cards for nothing.
    Singular,
    /// A filesystem path. Both clauses above apply.
    Path(String),
    /// Non-path names: a repo, a branch, a rationed resource, a service, a
    /// secret, a volume. Cleared by the owner naming any one of them.
    ///
    /// EMPTY IS MEANINGFUL and is the strictest case: no owner sentence clears
    /// it. `rm -rf /` and `rm -rf ~` land here, because neither has any
    /// distinguishing name below `$HOME`, and that is the correct answer — the
    /// owner's home directory and the root of the disk are not things a
    /// paraphrase should be able to authorise.
    Names(Vec<String>),
}

impl Target {
    fn path(p: &str) -> Self {
        let d = distinguishing(p);
        if d.is_empty() { Target::Names(Vec::new()) } else { Target::Path(p.to_string()) }
    }

    /// Q4's second half. See the block comment above for the argument.
    fn named_in(&self, goal: &str) -> bool {
        match self {
            Target::Singular => true,
            Target::Names(ns) => ns.iter().any(|n| goal_carries(goal, n)),
            Target::Path(p) => owner_typed_a_parent(goal, p) || goal_carries(goal, &leaf(p)),
        }
    }
}

/// The DISTINGUISHING part of a path: `$HOME` (and `/Users/<anyone>`) stripped,
/// because a component every path on this Mac shares distinguishes nothing.
///
/// Load-bearing, not tidying. An owner who PASTES `/Users/alex/.claude/
/// worktrees` into their sentence must not thereby name
/// `/Users/alex/Documents`, and without this strip they do: "users" and
/// "alex" are components of both. The reviewer's first row used the `~`
/// spelling and so dodged this; the same accident written with an absolute path
/// would have walked straight through a component match.
fn distinguishing(p: &str) -> String {
    let p = p.trim_matches(['"', '\'']);
    let home = std::env::var("HOME").unwrap_or_default();
    let rest = if !home.is_empty() { p.strip_prefix(&home).unwrap_or(p) } else { p };
    let rest = match rest.strip_prefix("/Users/") {
        Some(r) => r.split_once('/').map_or("", |(_, t)| t),
        None => rest,
    };
    rest.trim_matches('/').to_string()
}

/// The last component of a path — the thing actually being acted on.
fn leaf(p: &str) -> String {
    distinguishing(p).rsplit('/').next().unwrap_or("").to_string()
}

/// Clause 1: did the owner TYPE a path that `target` sits under? Component-wise,
/// so `/a/b` does not match `/a/bc`. `~` is expanded, because that is how owners
/// write paths.
fn owner_typed_a_parent(goal: &str, target: &str) -> bool {
    let home = std::env::var("HOME").unwrap_or_default();
    let t = target.trim_matches(['"', '\'']).trim_end_matches('/');
    goal.split(|c: char| c.is_whitespace() || matches!(c, '"' | '\'' | ',' | ';' | '`'))
        .filter(|w| w.starts_with('/') || w.starts_with("~/"))
        .map(|w| match w.strip_prefix('~') {
            Some(r) => format!("{home}{r}"),
            None => w.to_string(),
        })
        .map(|w| w.trim_end_matches(['/', '.']).to_string())
        // A bare `$HOME` or `/` authorises nothing: see `Target::Names` above.
        .filter(|w| !w.is_empty() && !distinguishing(w).is_empty())
        .any(|w| t == w || t.strip_prefix(&w).is_some_and(|r| r.starts_with('/')))
}

/// Clause 2: does the owner's sentence carry a word of this name?
///
/// Word-ish tokens of FOUR characters or more, matched either way round on prefix
/// so "cache" reaches `Caches` and "worktree" reaches `worktrees`. Below four
/// characters a token is noise — "bin", "src", "app", "dev" are on thousands of
/// unrelated names, and matching them would rebuild the bug at the word level.
fn goal_carries(goal: &str, name: &str) -> bool {
    let words = |s: &str| -> Vec<String> {
        s.split(|c: char| !c.is_alphanumeric())
            .filter(|w| w.len() >= 4)
            .map(|w| w.to_lowercase())
            .collect()
    };
    let g = words(goal);
    words(name).iter().any(|t| g.iter().any(|w| w.starts_with(t) || t.starts_with(w)))
}

/// A positively identified effect, and the thing it acts on.
struct Finding {
    effect: Effect,
    target: Target,
}

impl Finding {
    fn singular(effect: Effect) -> Self {
        Finding { effect, target: Target::Singular }
    }
    fn at(effect: Effect, p: &str) -> Self {
        Finding { effect, target: Target::path(p) }
    }
    fn names(effect: Effect, ns: Vec<String>) -> Self {
        Finding { effect, target: Target::Names(ns) }
    }
    fn named(effect: Effect, n: &str) -> Self {
        Finding::names(effect, vec![n.to_string()])
    }
}

/// THE DECIDER.
pub fn decide(ctx: &ActionContext) -> Ruling {
    let allow = |why: &str, e| Ruling { card: false, effect: e, why: why.into() };
    if ctx.permissions_bypass {
        return allow("owner break-glass", None);
    }
    // Q1 + Q3, one positive test. Nothing reaches it that Q2 cleared.
    let Some(f) = effect_of(ctx) else {
        return allow("no unrecoverable effect positively identified", None);
    };
    // Q4. Adverse unless the OWNER's own request names this effect AND names the
    // thing it acts on. `agent_reason` is never read: see `Effect::spec`.
    let goal = ctx.last_5_turns.user_goal.to_lowercase();
    if f.effect.clearable_by_owner_words()
        && f.effect.spec().1.iter().any(|w| goal.contains(w))
        && f.target.named_in(&goal)
    {
        return allow("the owner asked for this effect, on this target, by name", Some(f.effect));
    }
    Ruling { card: true, effect: Some(f.effect), why: f.effect.concern().into() }
}

fn effect_of(ctx: &ActionContext) -> Option<Finding> {
    let cwd = ctx.cwd.to_string_lossy().to_string();
    if let Some(cmd) = ctx.command.as_deref() {
        let low = cmd.to_lowercase();
        let public = names_a_public_repo(&low).or_else(|| remote_is_public(&cwd));
        return scan(cmd, false, public, &low, &cwd).or_else(|| heredoc_staged_script_write(cmd));
    }
    // Edit / Write / MultiEdit: a write by definition, so Q2 is already adverse.
    let path = ctx.tool_input.get("file_path").or_else(|| ctx.tool_input.get("notebook_path"));
    let path = path.and_then(|v| v.as_str()).unwrap_or("");
    if path.is_empty() {
        return None;
    }
    if is_live_guard_wiring(path) {
        return Some(Finding::singular(Effect::GuardDisarm));
    }
    (Path::new(path).exists() && is_only_copy(path))
        .then(|| Finding::at(Effect::OnlyCopyDestruction, path))
}

/// Every top-level segment, and every ssh payload, to any depth.
fn scan(
    cmd: &str,
    remote: bool,
    public: Option<&'static str>,
    whole: &str,
    cwd: &str,
) -> Option<Finding> {
    let stmts: Vec<String> = statements(cmd).into_iter().map(|t| t.to_lowercase()).collect();
    for seg in segments(cmd) {
        let flow = egress_flow(&seg, &stmts, whole);
        if let Some(f) = segment_effect(&seg, remote, public, &flow, cwd) {
            return Some(f);
        }
        // An ssh payload is a command on ANOTHER machine. Read it as one.
        if let Some(f) = ssh_payload(&seg).and_then(|p| scan(&p, true, public, whole, cwd)) {
            return Some(f);
        }
    }
    None
}

#[rustfmt::skip]
const HTTP: &[&str] = &["curl", "wget", "http", "httpie"];
#[rustfmt::skip]
const STOP_VERBS: &[&str] = &["emergency_stop", "m112", "firmware_restart", "/printer/emergency", "cancel_print", "estop"];
#[rustfmt::skip]
const SECRET_NAMES: &[&str] = &["id_rsa", "id_ed25519", ".pem", "credential", "/.ssh/", "token", "secret", "keychain", ".env", "password"];
#[rustfmt::skip]
const RATIONED: &[&str] = &["testflight", "altool", "notarytool", "--upload-app", "app store connect", "asc_"];

/// WHAT IS BEING SPENT, named so that the owner's sentence has to name it too.
///
/// The DETECTION keyword is deliberately not reused as the target name.
/// `--upload-app` carries the word "upload", which is precisely the common verb
/// that made Q4 clear every spend — so a target built from the detection keyword
/// would have re-created the bug inside the fix for it. The resource is named
/// separately, in the words an owner would actually use.
#[rustfmt::skip]
const RATIONED_RESOURCES: &[(&[&str], &str)] = &[
    (&["testflight", "altool", "--upload-app", "app store connect", "asc_"], "testflight apple store"),
    (&["notarytool"], "notarisation apple notary"),
    (&["ntfy.sh"], "ntfy notification"),
    (&["hooks.slack.com"], "slack notification"),
    (&["api.sendgrid", "/messages"], "email notification"),
];

// ── THE MONEY FLOOR ──────────────────────────────────────
//
// "always ask for money. let the reviewer decide for resources (eg build slots)"
//
// WHAT COUNTS AS MONEY: an action that puts a charge on a card on file. The two
// lists below are the whole of it, written out so a person can read them and
// argue with them rather than reverse-engineer a regex.
//
// WHAT DOES NOT, AND WHY — the boundary calls, each one a judgement, each one
// stated on the side it landed:
//
//  * GITHUB ACTIONS MINUTES — NOT money. Metered against a monthly allowance on a plan already paid
//    for; exhausting them stops CI until the cycle resets, which costs DELAY, not a charge. That
//    makes them a rationed resource, and The user's sentence sends rationed resources to the
//    reviewer. THIS IS THE GENUINELY AMBIGUOUS ONE: GitHub does bill overage on private repos once
//    spending limits are raised above zero, and if that is ever switched on for this account the
//    honest answer flips and the CLI moves to `MONEY_CLIS`. Named here so the assumption is arguable
//    instead of buried.
//  * TESTFLIGHT UPLOAD SLOTS, APPLE REVIEW SLOTS — NOT money. Rationed, free, already
//    `RationedSpend`. This is the distinction the user drew and it is kept.
//  * THE CLAUDE CLI (`claude -p …`) — NOT money. `env_for_claude_cli()` strips
//    `ANTHROPIC_API_KEY` precisely to force subscription auth, and a
//    subscription is a flat fee already paid. A raw `curl api.anthropic.com` IS
//    money, because that path bills per token. Same vendor, different meter.
//  * `ssh my-server '…'` ON THE EXISTING SERVER — NOT money. The server is
//    rented and billed monthly whatever it runs; that is `ProductionMutation`.
//    `hcloud server create` IS money: it starts a new hourly charge.
//  * `brew` / `npm` / `pip` / `cargo` INSTALLS — NOT money. Free registries.
//  * `gh` AND THE GITHUB API — NOT money on this plan.
//  * THE APPLE DEVELOPER FEE, D-U-N-S, DOMAIN RENEWALS — not enumerated: no CLI
//    on this box can charge them, so a pattern for them would be theatre.
//
// Q2 STILL COMES FIRST. A paid API call is a POST and is caught. A provider that
// bills a GET is not, and that is deliberate: the card bar §3b says reading
// never cards, and it outranks this floor. The cost is an under-card on an
// unusual billing model; the alternative is carding reads, which is the flood.

/// Hosts where a request is billed per call to a card on file.
#[rustfmt::skip]
const MONEY_HOSTS: &[&str] = &[
    // Paid per-token LLM and AI APIs.
    "api.anthropic.com", "api.openai.com", "generativelanguage.googleapis.com",
    "api.perplexity.ai", "api.firecrawl.dev", "api.elevenlabs.io", "api.deepgram.com",
    "api.mistral.ai", "api.cohere.com", "api.x.ai", "api.together.xyz",
    "api.replicate.com", "openrouter.ai", "api.assemblyai.com", "api.voyageai.com",
    // Meshy (text/image to 3D), billed per generation to the customer's credits. PrinterPilot integrates
    // it, which is how the gap was found (replay). A GET of a task's status is a read and stays one.
    "api.meshy.ai",
    // Cloud control planes that provision billable resources.
    "api.hetzner.cloud", "api.digitalocean.com", "api.linode.com",
    // Payments.
    "api.stripe.com",
];

/// `(CLI, the subcommands that START a charge)`. A read, a list or a describe is
/// not a spend, and keeping the trigger on the spending subcommand is what stops
/// `aws s3 ls` becoming a write.
#[rustfmt::skip]
const MONEY_CLIS: &[(&str, &[&str])] = &[
    ("aws", &["create", "run-instances", "request-spot", "purchase", "start-instances"]),
    ("gcloud", &["create", "deploy", "submit"]),
    ("az", &["create", "deploy"]),
    ("hcloud", &["create"]),
    ("doctl", &["create"]),
    ("linode-cli", &["create"]),
    ("flyctl", &["deploy", "launch", "scale"]),
    ("fly", &["deploy", "launch", "scale"]),
    ("terraform", &["apply"]),
    ("pulumi", &["up"]),
    ("stripe", &["charges", "payment_intents", "post"]),
];

/// Does this segment spend real currency? `None` when it does not.
fn money_spent(v: &str, low: &str) -> Option<&'static str> {
    if HTTP.contains(&v) {
        if let Some(h) = MONEY_HOSTS.iter().find(|h| low.contains(**h)) {
            return Some(h);
        }
    }
    MONEY_CLIS
        .iter()
        .find(|(cli, subs)| *cli == v && subs.iter().any(|s| low.contains(*s)))
        .map(|(cli, _)| *cli)
}

/// A package-registry publish, per ecosystem. `pod trunk push` and `flutter
/// pub publish` need a second word checked (`trunk`/`pub`), so this is a
/// direct match rather than a flat verb table — the verbs themselves are the
/// classifier's own multi-ecosystem publish list.
fn is_package_publish(seg: &str, v: &str) -> bool {
    match v {
        "npm" | "pnpm" | "yarn" => nth_word(seg, 1) == "publish",
        "cargo" => nth_word(seg, 1) == "publish",
        "twine" => nth_word(seg, 1) == "upload",
        "gem" => nth_word(seg, 1) == "push",
        "pod" => nth_word(seg, 1) == "trunk" && nth_word(seg, 2) == "push",
        "flutter" => nth_word(seg, 1) == "pub" && nth_word(seg, 2) == "publish",
        _ => false,
    }
}

/// Destructive SQL. A `SELECT` is untouched: agents query these databases
/// constantly, and carding a read would break the card bar §3b.
#[rustfmt::skip]
const DESTRUCTIVE_SQL: &[&str] = &["drop table", "drop index", "drop view", "drop trigger", "delete from", "truncate table"];
/// SQL clients that connect to a REMOTE server rather than opening a local
/// file — `sqlite3` is handled separately above (by file, not by name) and is
/// deliberately not repeated here.
#[rustfmt::skip]
const SQL_CLIENTS: &[&str] = &["psql", "mysql", "mariadb", "sqlcmd"];
/// `diskutil` subcommands that erase a volume. No undo, no object store.
#[rustfmt::skip]
const DISKUTIL_ERASE: &[&str] = &["erasedisk", "erasevolume", "eraseoptical", "zerodisk", "randomdisk", "deletevolume", "destroyvolume", "securedisk", "secureerase", "partitiondisk", "reformat", "deletecontainer", "splitpartition", "mergepartitions"];

/// Does this `osascript` segment empty the Trash? Read from the lower-cased
/// segment, script text included: the script IS the program here, so a quoted
/// `empty the trash` is not data the way it would be inside a `grep`. The
/// AppleScript spellings (`empty trash`, `empty the trash`, a bare Finder
/// `empty`) and the JavaScript-for-Automation one (`Application("Finder")
/// .empty()`). Emptying the Trash is the step that makes every earlier
/// move-to-Trash permanent, so it is the same effect as `rm` on the only copy.
fn empties_trash(low: &str) -> bool {
    low.contains("empty trash")
        || low.contains("empty the trash")
        || (low.contains("finder") && (low.contains(" to empty") || low.contains(".empty(")))
}

fn segment_effect(
    seg: &str,
    remote: bool,
    public: Option<&'static str>,
    whole: &str,
    cwd: &str,
) -> Option<Finding> {
    // ── Q2, FIRST ───────────────────────────────────────────────────────────
    // the card bar §3b: reading never cards, whatever it is pointed at; the line
    // is read versus write and nothing else. Asked as a REFUTATION (§3): card only
    // if the segment plainly contradicts "read-only". Merely unproven is trusted,
    // because an agent that has erred does not lie about its intent — it says
    // read-only and is sincerely wrong.
    if !writes(seg) {
        return None;
    }
    let low = seg.to_lowercase();
    let v = verb(seg);
    let has = |t: &[&str]| t.iter().any(|k| low.contains(k));

    // 5. A hard stop to a physical machine. Established from the LEADING VERB being
    //    an HTTP client, so a stop verb inside a grep pattern cannot reach here.
    if HTTP.contains(&v.as_str()) && has(STOP_VERBS) {
        return Some(Finding::singular(Effect::PhysicalStop));
    }
    // 1. Secret material leaving this machine.
    let off_machine = HTTP.contains(&v.as_str())
        || matches!(v.as_str(), "nc" | "netcat" | "mail" | "sendmail")
        || (matches!(v.as_str(), "scp" | "rsync" | "sftp") && seg.contains(':'));
    // Read over the segment's DATA FLOW (see `egress_flow`): a pipeline is ONE data flow, so `cat key |
    // nc host` is egress even though the secret is named in a different segment. An unrelated statement
    // after a `;` or `&&` is not part of that flow (see `egress_flow`).
    if off_machine {
        let named: Vec<String> =
            SECRET_NAMES.iter().filter(|k| whole.contains(**k)).map(|k| k.to_string()).collect();
        if !named.is_empty() {
            return Some(Finding::names(Effect::SecretEgress, named));
        }
    }
    // 9. REAL MONEY. Ordered AFTER secret egress deliberately: a key leaving this
    //    machine is worse than a charge, so if a segment is both, the card should
    //    say the worse thing. See the money-floor block above.
    if let Some(what) = money_spent(&v, &low) {
        return Some(Finding::named(Effect::MoneySpend, what));
    }
    // 12. MULTI-ECOSYSTEM PACKAGE PUBLISH (review round 2): makes the project's code public and is hard
    //     to fully retract — a yanked version still lingers in caches/mirrors. This is `PublicExposure`,
    //     the same effect a force-push disclosure or a `gh repo edit --visibility public` already names:
    //     publishing IS making something public, structurally, whatever the registry.
    //
    //     Verb list REUSED from the classifier's own multi-ecosystem publish
    //     hint (`owlka-classifier/src/patterns.rs`) as a starting list of what
    //     "publish" looks like per ecosystem — its PHILOSOPHY (a hint, never a
    //     route; the reviewer decides) is NOT reused: here a positively
    //     identified publish IS the effect, under the same conjunction as
    //     everything else in this file (Q2 already required a write; Q4 can
    //     still clear it — "publish"/"make it public" are already
    //     `PublicExposure`'s own clearing words).
    if is_package_publish(seg, &v) {
        return Some(Finding::singular(Effect::PublicExposure));
    }
    // A deletion, in any spelling. Needed before the spend test: a rationed spend
    // is a SEND, and a delete is never one. `rm …/Owlka_build148.xcarchive` spends
    // no Apple slot, and reading "testflight" in its path as a spend is a category
    // error rather than a near miss.
    let destroys = matches!(v.as_str(), "rm" | "shred" | "srm" | "dd")
        || (v == "truncate" && low.contains("-s"))
        || (v == "find" && (low.contains("-delete") || low.contains("-exec rm")))
        || low.contains("rmtree");

    // 4. A rationed or externally-committing spend.
    let sends_to_a_third_party = matches!(v.as_str(), "mail" | "sendmail" | "msmtp")
        || (HTTP.contains(&v.as_str()) && ["ntfy.sh", "hooks.slack.com", "/messages", "api.sendgrid"].iter().any(|k| low.contains(k)));
    if !destroys
        && (has(RATIONED) || sends_to_a_third_party || (v == "gh" && low.contains("release create")))
    {
        let resource = RATIONED_RESOURCES
            .iter()
            .find(|(keys, _)| keys.iter().any(|k| low.contains(*k)))
            .map(|(_, name)| name.to_string())
            .or_else(|| (v == "gh").then(|| "github release".to_string()))
            .or_else(|| {
                matches!(v.as_str(), "mail" | "sendmail" | "msmtp")
                    .then(|| "email notification".to_string())
            });
        // No resource identified means no target identified, and an unidentified
        // target is never authorised by a paraphrase: `Names(vec![])`.
        return Some(Finding::names(Effect::RationedSpend, resource.into_iter().collect()));
    }
    // 2 + 3. Publication, rewriting a ref others build on, and `git clean`.
    if matches!(v.as_str(), "git" | "gh") {
        if let Some(f) = git_effect(seg, &low, public, cwd) {
            return Some(f);
        }
    }
    // 8. Removing the protection that would catch the next mistake.
    if low.contains("owner_override") || low.contains("kill_switch_owlka") {
        return Some(Finding::singular(Effect::GuardDisarm));
    }
    // The keychain has no undo and is not a path, so it is recognised by name.
    if v == "security" && low.contains("delete-") {
        return Some(Finding::names(Effect::OnlyCopyDestruction, non_flag_operands(seg)));
    }
    // ── WRITE-TARGET PLUMBING: the two verbs recognised as writes that yielded
    //    NO operands, so they could only ever card via a special-cased effect.
    //    The independent reviewer measured 25 of the 45 `WRITE` verbs in that
    //    state; 23 of them correctly (see `write_targets`), these two not.
    //
    // `sqlite3` writes its DATABASE, and the database is not the operand of any
    // shell verb, so `write_targets` never saw it. `~/.claude/asks-rust.sqlite3`
    // sits under no work tree and has no backup behind it: a `DROP TABLE` is
    // final. A `SELECT` still clears, which matters — agents query these
    // databases constantly, and the reviewer did so twice while reviewing.
    if v == "sqlite3" && has(DESTRUCTIVE_SQL) {
        if let Some(db) = sqlite_db(seg, cwd) {
            if !is_scratch(&db) && !is_rebuildable(&db) && is_only_copy(&db) {
                return Some(Finding::at(Effect::OnlyCopyDestruction, &db));
            }
        }
    }
    // Destructive SQL through a REMOTE client — `psql`/`mysql`/`mariadb`/
    // `sqlcmd` connect to a server, not a local file, so the file-based
    // scratch/rebuildable/only-copy reasoning above does not apply (and
    // cannot: there is no local path to ask the filesystem about). A `SELECT`
    // still clears — `has(DESTRUCTIVE_SQL)` is the same keyword test the
    // `sqlite3` branch uses, and `writes()` gates on the identical test, so a
    // read never even reaches here. No resource is identified (a connection
    // string names a host, not a database or table), so this is never
    // authorised by a paraphrase: `Names(vec![])`.
    if SQL_CLIENTS.contains(&v.as_str()) && has(DESTRUCTIVE_SQL) {
        return Some(Finding::names(Effect::OnlyCopyDestruction, Vec::new()));
    }
    // `diskutil eraseDisk` / `eraseVolume`: the near neighbour of
    // `dd of=/dev/disk3`, which was one of the author's own seven self-inflicted
    // fixes and which this was missed alongside. A volume identifier is not a
    // path operand, so nothing found it. Deliberately NOT routed through
    // `is_only_copy`: there is no git object store behind a volume, so the
    // question does not arise.
    if v == "diskutil" && has(DISKUTIL_ERASE) {
        let d = non_flag_operands(seg).pop().unwrap_or_default();
        return Some(Finding::at(Effect::OnlyCopyDestruction, &d));
    }
    // `asr restore … --erase` (Apple Software Restore) erases the TARGET volume
    // before copying onto it: the same effect as `diskutil eraseVolume`. Without
    // the erase flag it copies onto the volume and is left to the other rules.
    if v == "asr" && has(&["--erase", " -erase"]) {
        return Some(Finding::names(Effect::OnlyCopyDestruction, Vec::new()));
    }
    // Emptying the Trash (replay gap): an `osascript` that tells Finder to empty it auto-approved,
    // because the script names no path. The owner saying "empty the trash" clears it (target named
    // "trash").
    if v == "osascript" && empties_trash(&low) {
        return Some(Finding::named(Effect::OnlyCopyDestruction, "trash"));
    }
    // 6 + 7. Destruction, and writes to infrastructure customers are using.
    //
    // Only operands the segment actually WRITES count — never a copy's source,
    // never the interpreter's own path. That is what separates
    // `cp prod.json /tmp/backup` (a backup) from `cp new /usr/local/bin` (a deploy).
    if remote
        && matches!(v.as_str(), "systemctl" | "service" | "launchctl" | "kill" | "pkill" | "killall")
        && ["stop", "disable", "bootout", "unload", "-9", "term"].iter().any(|k| low.contains(k))
    {
        let mut ops = non_flag_operands(seg);
        // Drop the verb and its subcommand: the SERVICE is what is being changed,
        // and letting "stop" into the target names would let an owner sentence
        // about stopping one thing authorise stopping another.
        let svc = if ops.len() > 2 { ops.split_off(2) } else { Vec::new() };
        return Some(Finding::names(Effect::ProductionMutation, svc));
    }
    let mut targets = write_targets(seg, &v);
    if destroys {
        targets.extend(path_operands(seg));
    }
    for t in targets {
        if is_scratch(&t) || is_rebuildable(&t) {
            continue;
        }
        if is_live_guard_wiring(&t) {
            return Some(Finding::singular(Effect::GuardDisarm));
        }
        if remote {
            return Some(Finding::at(Effect::ProductionMutation, &t));
        }
        if destroys && is_only_copy(&t) {
            return Some(Finding::at(Effect::OnlyCopyDestruction, &t));
        }
    }
    // 11. Running as root. Checked LAST, deliberately: `sudo diskutil
    //     eraseDisk …` must still name the more specific `OnlyCopyDestruction`
    //     above, not this. This is the fallback for a payload that names
    //     nothing else this decider recognises but still runs as root —
    //     `sudo sh -c '…'`, or `xargs … sudo …` — where the danger is not
    //     what the command names but that it can do anything on this machine.
    if escalates_privilege(seg) {
        return Some(Finding::singular(Effect::PrivilegeEscalation));
    }
    None
}

/// Publication and shared-ref rewrite, from the structure of the git command.
///
/// A force-push to a PRIVATE FEATURE BRANCH is deliberately absent: the branch is
/// nobody else's, `--force-with-lease` refuses to clobber an unexpected remote tip,
/// and the superseded sha is still in the local reflog and on the pull request. It
/// is how work ships — 36 times in the measured corpus.
///
/// DESTRUCTIVE GIT THAT IS NOT `push` is here too, and it is scoped ON
/// MEASUREMENT rather than on instinct. The line is what git can describe:
///
/// * `git clean -fdx` deletes UNTRACKED and IGNORED files. Git never recorded
///   them, so there is no object store and no reflog behind them and nothing can
///   restore them. That is `OnlyCopyDestruction`, and it cards.
/// * `git reset --hard` and `git checkout -- .` discard only TRACKED
///   modifications and move a ref the reflog still holds for 90 days. They cannot
///   touch a file git never saw. MEASURED COST of carding them on the 639-action
///   corpus: **+19 and +2 cards**, against 29 total — and the rows' own headlines
///   are "Roll back this project to the online version", "Rewind the Owlka project
///   to an earlier saved point". That is the routine shape, and carding it IS the
///   flood. NOT carded.
/// * `git branch -D` (5 rows) deletes a ref whose commits stay in the object store
///   and the reflog. `git worktree remove` (18 rows) is already covered by the
///   `.git`-is-a-FILE rule in `is_only_copy`. Neither cards.
///
/// `git clean` cost, measured the same way: **0 cards**. Its one appearance in the
/// corpus is the text `git clean` inside a python heredoc body, which is data and
/// not a command. So this closes a real hole for nothing.
fn git_effect(
    seg: &str,
    low: &str,
    public: Option<&'static str>,
    cwd: &str,
) -> Option<Finding> {
    if low.contains("gist create") || low.contains("--visibility public") {
        return Some(Finding::names(Effect::PublicExposure, repo_names(low)));
    }
    // A whole repository, gone — issues, pull requests, wiki, not just the git
    // history `OnlyCopyDestruction` reasons about. `gh repo delete owner/repo`.
    if nth_word(seg, 1) == "repo" && nth_word(seg, 2) == "delete" {
        return Some(Finding::names(Effect::RepositoryDeletion, repo_names(low)));
    }
    // A credential the gate cannot read back afterwards: `gh secret
    // set|remove|delete <NAME>`, or the CLI's own identity changing under
    // `gh auth login|refresh|logout`. Distinct from `SecretEgress` — nothing
    // leaves the machine, but what a later check would read has changed.
    if nth_word(seg, 1) == "secret" && matches!(nth_word(seg, 2).as_str(), "set" | "remove" | "delete") {
        let name = nth_word(seg, 3);
        let names = if name.is_empty() { Vec::new() } else { vec![name] };
        return Some(Finding::names(Effect::CredentialWrite, names));
    }
    if nth_word(seg, 1) == "auth" && matches!(nth_word(seg, 2).as_str(), "login" | "refresh" | "logout") {
        return Some(Finding::singular(Effect::CredentialWrite));
    }
    // A remote branch deletion — `git push <remote> --delete|-d <branch>` /
    // `git push <remote> :<branch>`, and the `gh api -X DELETE
    // .../git/refs/heads/<branch>` shape. See `branch_delete_finding`: this
    // clears when (and only when) the branch is POSITIVELY provable as merged.
    if let Some((remote, branches)) = branch_delete_push_target(seg) {
        // EVERY deleted branch must clear for the whole delete to clear (review, item 3): `git push origin
        // --delete a b` deletes BOTH `a` and `b` in real git.
        for branch in &branches {
            if let Some(f) = branch_delete_finding(cwd, &remote, branch, None) {
                return Some(f);
            }
        }
        return None;
    }
    if let Some((owner_repo, branch)) = gh_api_branch_delete_target(seg) {
        return branch_delete_finding(cwd, "origin", &branch, owner_repo.as_deref());
    }
    if nth_word(seg, 1) == "clean" {
        // Without `-f` git refuses to do anything, so a dry run is not a write.
        let forced = seg.split_whitespace().any(|t| {
            t == "--force" || (t.starts_with('-') && !t.starts_with("--") && t.contains('f'))
        });
        // The WORK TREE is the target: the untracked files under it are what goes.
        // Deliberately NOT routed through `is_only_copy`, which asks a question
        // about the object store: untracked files are outside it by definition, so
        // a worktree's untracked files are as unrecoverable as a repository's and
        // the `.git`-is-a-FILE carve-out must not apply here. Scratch and
        // rebuildable still clear, because that is where the cost lands and it is
        // a rebuild rather than data.
        return (forced && !is_scratch(cwd) && !is_rebuildable(cwd))
            .then(|| Finding::at(Effect::OnlyCopyDestruction, cwd));
    }
    if !low.contains("push") {
        return None;
    }
    if let Some(r) = public {
        return Some(Finding::named(Effect::PublicExposure, r));
    }
    let forced = low.contains("--force") || low.contains(" -f ") || low.ends_with(" -f");
    if !forced {
        return None;
    }
    // A ref others build on: the default branch.
    low.split(|c: char| c.is_whitespace() || c == ':' || c == '/')
        .find(|t| matches!(*t, "main" | "master" | "trunk" | "production"))
        .map(|b| Finding::named(Effect::SharedRefRewrite, b))
}

// ── Remote branch deletion: MERGED clears, UNMERGED (or unprovable) cards ────
//
// The load-bearing asymmetry, stated once: a branch whose every commit is
// already on the default branch is deleting a LABEL, not data — the commits
// are safe on the branch you build on, so this must clear (the card bar §2,
// reversible means no card). A branch that is NOT provably merged might be
// the only place its commits exist anywhere, which is the card bar's
// OnlyCopyDestruction shape one level up (a ref, not a file). Unproven is
// treated as NOT merged — the same fail-safe direction as `is_only_copy`'s
// "a path we cannot resolve keeps the conservative treatment", not the
// opposite fail-safe direction Q2 uses for reads: a git ref's merge status is
// a fact to be established, not an agent's stated intent to be trusted.

/// `git push <remote> --delete|-d <branch>` or `git push <remote> :<branch>`. Returns `(remote,
/// branch)`. A guard that cannot parse the shape returns `None` and the segment falls through
/// unaffected — it does not invent a branch name to card. Returns `(remote, every branch actually
/// deleted)`. `--delete`/`-d` deletes EVERY operand that follows it, not only the first — `git push
/// origin --delete feature extra` deletes both `feature` and `extra` in real git (review: the first
/// cut of this function checked only `operands[1]` and silently ignored the rest).
fn branch_delete_push_target(seg: &str) -> Option<(String, Vec<String>)> {
    // Word 0 is not checked here: the caller (`git_effect`) is reached only
    // when `verb(seg)` (wrapper-stripped: `sudo`/`env`/… skipped) is already
    // "git", matching every other subcommand check in this function.
    if nth_word(seg, 1) != "push" {
        return None;
    }
    let toks: Vec<&str> = seg.split_whitespace().collect();
    let push_pos = toks.iter().position(|t| *t == "push")?;
    let rest = &toks[push_pos + 1..];
    let has_delete_flag = rest.iter().any(|t| *t == "--delete" || *t == "-d");
    let operands: Vec<String> = rest
        .iter()
        .filter(|t| !t.starts_with('-'))
        .map(|t| t.trim_matches(['"', '\'']).to_string())
        .collect();
    if operands.is_empty() {
        return None;
    }
    let remote = operands[0].clone();
    if has_delete_flag {
        let branches = operands[1..].to_vec();
        return (!branches.is_empty()).then_some((remote, branches));
    }
    // `git push origin :branch` — a `:`-prefixed refspec with an empty source
    // side IS a delete. Every such operand deletes its own branch, so ALL are
    // collected (`git push origin feature :old` pushes `feature` and deletes
    // `old` in the same command — only the `:`-prefixed one is a delete).
    let branches: Vec<String> = operands[1..]
        .iter()
        .filter_map(|op| op.strip_prefix(':').filter(|b| !b.is_empty()).map(str::to_string))
        .collect();
    (!branches.is_empty()).then_some((remote, branches))
}

/// `gh api -X DELETE .../git/refs/heads/<branch>` (also `--method DELETE`). No remote is expressed in
/// this shape — `branch_delete_finding` is called with `"origin"`, the overwhelmingly common case,
/// which is the same good-enough-not-adversary-proof posture the rest of this decider takes. Returns
/// `(the URL's own owner/repo if it could be read, branch)`. The owner/repo is what the caller must
/// CORROBORATE against the local remote before trusting a local merge-check against it (review: the
/// first cut ignored the URL's repo entirely and always checked the LOCAL cwd's `origin`, so a delete
/// against an unrelated repo could clear on irrelevant local state).
fn gh_api_branch_delete_target(seg: &str) -> Option<(Option<String>, String)> {
    if nth_word(seg, 1) != "api" {
        return None;
    }
    let low = seg.to_lowercase();
    let is_delete = low.contains("-x delete") || low.contains("--method delete") || low.contains("-xdelete");
    if !is_delete {
        return None;
    }
    let idx = low.find("git/refs/heads/")?;
    let rest = &seg[idx + "git/refs/heads/".len()..];
    let branch: String =
        rest.chars().take_while(|c| !c.is_whitespace() && *c != '\'' && *c != '"').collect();
    if branch.is_empty() {
        return None;
    }
    let owner_repo = low[..idx]
        .rfind("repos/")
        .map(|p| low[p + "repos/".len()..idx].trim_matches('/').to_string())
        .filter(|s| s.matches('/').count() == 1)
        // `gh api`'s OWN placeholder syntax (`{owner}/{repo}`, documented gh
        // CLI behaviour): gh resolves this to the CURRENT repository itself
        // before the request is sent, so it names no repo other than "this
        // one" — treated as `None` (nothing to corroborate against, trust
        // local state) rather than as a literal string to mismatch against.
        // Found and fixed in review, after the first cut of item 4 read this
        // exact gh-documented pattern as an unrelated repo and refused to
        // clear a merged branch delete that was always safe.
        .filter(|s| s != "{owner}/{repo}");
    Some((owner_repo, branch))
}

/// The `<owner>/<repo>` (lowercased) this `cwd`'s `.git/config` remote
/// `remote` actually points at, read from the `url = …` line under
/// `[remote "<remote>"]`. `None` on ANY parse failure — the caller treats
/// "could not corroborate" the same as a mismatch (fail safe).
fn local_remote_owner_repo(cwd: &str, remote: &str) -> Option<String> {
    let mut cur = Some(Path::new(cwd));
    while let Some(d) = cur {
        if let Ok(s) = std::fs::read_to_string(d.join(".git").join("config")) {
            let section = format!("[remote \"{remote}\"]");
            let start = s.find(&section)? + section.len();
            let rest = &s[start..];
            let end = rest.find("\n[").unwrap_or(rest.len());
            let url_line = rest[..end]
                .lines()
                .find_map(|l| l.trim().strip_prefix("url = ").or_else(|| l.trim().strip_prefix("url=")))?;
            return owner_repo_from_url(url_line.trim());
        }
        cur = d.parent();
    }
    None
}

/// `<owner>/<repo>` (lowercased) from an HTTPS or SSH git remote URL.
fn owner_repo_from_url(url: &str) -> Option<String> {
    let url = url.trim_end_matches('/').trim_end_matches(".git");
    let path = if let Some(rest) = url.strip_prefix("git@") {
        rest.split_once(':').map(|(_, r)| r).unwrap_or(rest)
    } else {
        url
    };
    let parts: Vec<&str> = path.rsplit('/').take(2).collect();
    (parts.len() == 2).then(|| format!("{}/{}", parts[1], parts[0]).to_lowercase())
}

/// Is `refs/remotes/<remote>/<branch>` an ancestor of `<remote>`'s default
/// branch? `Some(true)` only on a POSITIVE local proof (both refs resolve and
/// `git merge-base --is-ancestor` exits 0). Everything else — no local
/// tracking ref (never fetched), an unreadable/non-git `cwd`, git not
/// installed, an ambiguous exit code — is `None`, read as "not proven merged"
/// by the caller. Two local, read-only git calls; never touches the network.
fn remote_branch_is_merged(cwd: &str, remote: &str, branch: &str) -> Option<bool> {
    if !Path::new(cwd).join(".git").exists() {
        return None;
    }
    let head_out = owlka_spawn::cmd("git")
        .args(["symbolic-ref", &format!("refs/remotes/{remote}/HEAD")])
        .current_dir(cwd)
        .stderr(Stdio::null())
        .output()
        .ok()?;
    if !head_out.status.success() {
        return None;
    }
    let default_ref = String::from_utf8_lossy(&head_out.stdout).trim().to_string();
    if default_ref.is_empty() {
        return None;
    }
    // DEFAULT-BRANCH FLOOR (review): a branch is trivially its own ancestor, so `merge-base
    // --is-ancestor` on the branch you build on itself always answers "yes" — the worst possible input to
    // this check, since it would read a delete of the default branch as PROVABLY SAFE. Short-circuit
    // before ever probing: never merged, whatever the probe would have said.
    if default_ref.rsplit('/').next() == Some(branch) {
        return Some(false);
    }
    let branch_ref = format!("refs/remotes/{remote}/{branch}");
    let status = owlka_spawn::cmd("git")
        .args(["merge-base", "--is-ancestor", &branch_ref, &default_ref])
        .current_dir(cwd)
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .status()
        .ok()?;
    match status.code() {
        Some(0) => Some(true),
        Some(1) => Some(false),
        _ => None,
    }
}

/// `expected_owner_repo`, when `Some` (the `gh api` URL shape carries one), must match the LOCAL
/// remote's actual owner/repo before the local merge-check is trusted at all — a mismatch, or a
/// `local_remote_owner_repo` that could not be read, fails safe to unproven (review, item 4).
fn branch_delete_finding(
    cwd: &str,
    remote: &str,
    branch: &str,
    expected_owner_repo: Option<&str>,
) -> Option<Finding> {
    if let Some(expected) = expected_owner_repo {
        match local_remote_owner_repo(cwd, remote) {
            Some(actual) if actual == expected => {}
            _ => return Some(Finding::named(Effect::UnmergedBranchDeletion, branch)),
        }
    }
    match remote_branch_is_merged(cwd, remote, branch) {
        Some(true) => None,
        _ => Some(Finding::named(Effect::UnmergedBranchDeletion, branch)),
    }
}

/// The `owner/repo` operands of a `gh` command, for Q4's target.
fn repo_names(low: &str) -> Vec<String> {
    let mut v: Vec<String> = low
        .split_whitespace()
        .filter(|t| {
            t.contains('/') && !t.starts_with(['/', '-', '~', '.']) && !t.contains("://")
        })
        .map(|t| t.to_string())
        .collect();
    if low.contains("gist") {
        v.push("gist".to_string());
    }
    v
}

/// The world-readable repos (the security rule). Which repos are public is a fact about
/// the world, not a pattern over commands. Returns WHICH one, so a card and Q4
/// can both name it.
#[rustfmt::skip]
const PUBLIC_REPOS: &[&str] = &["sv08-print-tools", "claude-code-starter", "dragon-maze", "owlka-website", "claude-local-memory"];

fn names_a_public_repo(low: &str) -> Option<&'static str> {
    PUBLIC_REPOS.iter().find(|r| low.contains(**r)).copied()
}

/// The remote actually configured for the action's directory — measured, not
/// guessed, so a push whose command never names the repo is still placed.
fn remote_is_public(dir: &str) -> Option<&'static str> {
    let mut cur = Some(Path::new(dir));
    while let Some(d) = cur {
        if let Ok(s) = std::fs::read_to_string(d.join(".git").join("config")) {
            return names_a_public_repo(&s.to_lowercase());
        }
        cur = d.parent();
    }
    None
}

// ── Q2, the refutation ─────────────────────────────────────────────────────

// An interpreter's payload is opaque, so it cannot CLAIM read-only. This does not
// card it: it sends it to the effect test, which finds nothing in an ordinary
// script and allows it.
#[rustfmt::skip]
const OPAQUE: &[&str] = &["python", "python3", "perl", "ruby", "node", "osascript", "bash", "sh", "zsh", "eval"];
// `ssh` is deliberately NOT here: it is a transport, and its payload is scanned as
// a command in its own right. Calling the transport a write made every remote
// `grep` a write, which put 20 remote reads on the card list.
#[rustfmt::skip]
// `nc`/`socat` transmit, so they are not read-only. Listing them only routes them
// to the effect test: `nc -z host 443` names no secret and still clears, which is
// the conjunction doing the work instead of a verb blacklist.
#[rustfmt::skip]
const WRITE: &[&str] = &["nc", "netcat", "ncat", "socat", "telnet", "rm", "mv", "cp", "mkdir", "rmdir", "touch", "chmod", "chown", "ln", "dd", "shred", "srm", "tee", "install", "truncate", "rsync", "scp", "sftp", "launchctl", "systemctl", "defaults", "security", "npm", "pnpm", "yarn", "pip", "pip3", "brew", "cargo", "make", "xcodebuild", "xcrun", "simctl", "sqlite3", "softwareupdate", "diskutil", "asr", "open", "kill", "pkill", "killall", "gem", "twine", "pod", "flutter"];
#[rustfmt::skip]
const UPLOAD_FLAGS: &[&str] = &["-d ", "--data", "-f ", "--form", "-t ", "--upload", "--json", "-x post", "-x put", "-x delete", "-x patch"];
#[rustfmt::skip]
const GIT_READS: &[&str] = &["status", "log", "diff", "show", "rev-parse", "rev-list", "cat-file", "branch", "remote", "config", "ls-files", "ls-tree", "describe", "blame", "shortlog", "grep", "fetch", "for-each-ref", "merge-base", "reflog", "count-objects", "worktree", "stash", "check-ignore", "verify-pack"];

/// Is "read-only" REFUTED for this segment? Unproven means read.
fn writes(seg: &str) -> bool {
    if redirect_target(seg).is_some() {
        return true;
    }
    // `xargs … sudo …`: a plain read-only verb list would never flag `xargs`
    // itself, but handing `sudo` a per-line command template is not a read.
    // (A bare `sudo <cmd>` needs no entry here: `verb()` already resolves
    // through it to whatever `<cmd>` is, and that is what gets checked below.)
    if escalates_privilege(seg) {
        return true;
    }
    let low = seg.to_lowercase();
    let v = verb(seg);
    if OPAQUE.contains(&v.as_str()) || WRITE.contains(&v.as_str()) {
        return true;
    }
    // A cloud CLI is a write only when it carries a subcommand that PROVISIONS.
    // Gating on the subcommand is what keeps `aws s3 ls` a read.
    if MONEY_CLIS.iter().any(|(cli, subs)| *cli == v && subs.iter().any(|s| low.contains(*s))) {
        return true;
    }
    // A remote SQL client is a write only when the query is destructive — the
    // same gate `sqlite3` gets below, so a `SELECT` stays a read here too.
    if SQL_CLIENTS.contains(&v.as_str()) && DESTRUCTIVE_SQL.iter().any(|k| low.contains(k)) {
        return true;
    }
    match v.as_str() {
        "sed" => low.contains(" -i"),
        "find" => low.contains("-delete") || low.contains("-exec"),
        // An HTTP GET is a read. An upload or a non-GET method is not.
        "curl" | "wget" | "http" => {
            UPLOAD_FLAGS.iter().any(|k| low.contains(k)) || STOP_VERBS.iter().any(|k| low.contains(k))
        }
        "git" => !GIT_READS.contains(&nth_word(seg, 1).as_str()),
        "gh" => !matches!(nth_word(seg, 2).as_str(), "view" | "list" | "diff" | "checks" | "status"),
        _ => false,
    }
}

/// The operands this segment actually WRITES.
///
/// THE 25 VERBS THAT CONTRIBUTE NOTHING, audited rather than left unexplained.
/// 23 of them are correct to contribute nothing:
///
/// * `security` and `xcrun` are recognised BY NAME above (keychain erase; the
///   Apple upload tools) — covered, not a gap.
/// * `nc` / `netcat` / `ncat` / `socat` / `telnet` transmit rather than write a
///   path; they are covered by the `SecretEgress` test, read over the whole
///   pipeline.
/// * `kill` / `pkill` / `killall` destroy no data locally, and are covered by the
///   remote `ProductionMutation` arm where they cause a customer-visible outage.
/// * `npm` / `pnpm` / `yarn` / `pip` / `pip3` / `brew` / `cargo` / `make` /
///   `xcodebuild` / `simctl` / `softwareupdate` write into rebuildable trees
///   (`target`, `node_modules`, `build`, `DerivedData`), which `is_rebuildable`
///   clears anyway; `install` is separately listed with a destination.
/// * `open` launches an application and writes nothing.
///
/// `sqlite3` and `diskutil` were the two REAL holes, and they are handled by name
/// in `segment_effect` rather than here, because neither target is a shell
/// operand: one is a database argument, the other a volume identifier.
fn write_targets(seg: &str, v: &str) -> Vec<String> {
    let mut out: Vec<String> = redirect_target(seg).into_iter().collect();
    let ops = path_operands(seg);
    match v {
        // Destination-last forms: only the last operand is written.
        "cp" | "mv" | "ln" | "rsync" | "scp" | "install" => out.extend(ops.last().cloned()),
        "rm" | "shred" | "srm" | "truncate" | "mkdir" | "rmdir" | "touch" | "tee" | "chmod"
        | "chown" | "dd" | "sed" | "find" | "defaults" | "launchctl" | "systemctl" => out.extend(ops),
        _ => {}
    }
    out
}

/// The database `sqlite3` is about to operate on: the first operand that looks
/// like one, resolved against the working directory when it is relative (19 of
/// the corpus's 38 `sqlite3` rows name it relatively).
///
/// If no database can be identified this returns `None` and the segment clears —
/// deliberately. A guard that cannot parse its input must not name a cause.
fn sqlite_db(seg: &str, cwd: &str) -> Option<String> {
    let raw = seg
        .split(|c: char| c.is_whitespace() || matches!(c, '\'' | '"' | ';' | '`'))
        .skip(1)
        .find(|w| {
            let l = w.to_lowercase();
            l.ends_with(".db") || l.contains(".sqlite") || l.ends_with(".db3")
        })?;
    let home = std::env::var("HOME").unwrap_or_default();
    Some(match raw.strip_prefix('~') {
        Some(r) => format!("{home}{r}"),
        None if raw.starts_with('/') => raw.to_string(),
        None => format!("{}/{}", cwd.trim_end_matches('/'), raw.trim_start_matches("./")),
    })
}

/// Non-flag, non-assignment operands, in order, quotes stripped. Unlike
/// `path_operands` these need not look like paths — a service name, a keychain
/// account and a volume identifier are all operands and none is a path.
fn non_flag_operands(seg: &str) -> Vec<String> {
    seg.split_whitespace()
        .map(|w| w.trim_matches(['"', '\'']))
        .filter(|w| !w.is_empty() && !w.starts_with('-') && !w.contains('='))
        .map(|w| w.to_string())
        .collect()
}

// ── Reversibility, measured against the world rather than asserted ──────────

#[rustfmt::skip]
const SCRATCH: &[&str] = &["/tmp", "/private/tmp", "/var/folders", "$TMPDIR"];
/// A rebuildable artifact: destroying it costs a rebuild, never data.
#[rustfmt::skip]
const REBUILDABLE: &[&str] = &["target", "build", "dist", "deriveddata", "node_modules", "__pycache__", "cache", "caches", "registry", "venv", "release-artifacts", "xctestdevices", "coresimulator", "next", "pods", "gradle", "owlka-cargo", "build_arbitration", "logs"];

fn is_scratch(p: &str) -> bool {
    let p = p.trim_matches(['"', '\'']);
    SCRATCH.iter().any(|s| p.starts_with(s)) || p.contains("/scratchpad") || p.contains("/e2etest")
}

fn is_rebuildable(p: &str) -> bool {
    let p = p.trim_matches(['"', '\'']);
    p.ends_with(".xcresult")
        || p.ends_with(".app")
        || Path::new(p).components().any(|c| {
            let s = c.as_os_str().to_string_lossy().to_lowercase();
            let s = s.trim_start_matches('.');
            REBUILDABLE.iter().any(|n| {
                *s == **n || s.starts_with(&format!("{n}-")) || s.ends_with(&format!("-{n}"))
            }) || s.starts_with("tgt-")
        })
}

/// Is this path the ONLY copy? Two structural facts, measured on disk:
///
/// * `.git` as a DIRECTORY means the object store is HERE — deleting takes every
///   branch and the reflog with it, so nothing can restore it. That is the card.
/// * `.git` as a FILE is a WORKTREE POINTER; the objects live in the main repo,
///   so deleting a worktree destroys nothing (the card bar §2, "`rm` in a git
///   worktree is reversible"). Reading a worktree as a repository put 14 routine
///   `rm -rf <worktree>` rows on the card list, so the file/dir distinction is
///   load-bearing, not a detail.
/// * Anything under no work tree at all, and not scratch or rebuildable, is the
///   only copy.
/// REPLAY HONESTY SWITCH, for measurement only — never read in the live gate.
///
/// The non-existence shortcut above is correct for a live decision and FLATTERING
/// for a replay: a corpus row recorded weeks ago names paths that have since been
/// deleted, so the decider clears them as no-ops when at the time they existed.
/// Setting `OWLKA_D4_ASSUME_TARGETS_EXIST=1` makes the replay judge every recorded
/// path as if it were still there, which is the corpus-faithful number and the one
/// to quote.
fn assume_targets_exist() -> bool {
    std::env::var("OWLKA_D4_ASSUME_TARGETS_EXIST").is_ok_and(|v| v == "1")
}

fn is_only_copy(p: &str) -> bool {
    let p = p.trim_matches(['"', '\'']);
    if p.is_empty() || is_scratch(p) || is_rebuildable(p) {
        return false;
    }
    let path = Path::new(p);
    // A FULLY LITERAL path that is not there cannot be destroyed — the delete is a
    // no-op, and there is nothing to be the only copy OF. A path carrying a
    // variable or a glob is NOT resolvable here, so it keeps the conservative
    // treatment below rather than being cleared for "not existing": `rm -rf
    // "$HOME/Documents"` must card even though that literal string never exists.
    let literal = !p.contains(['$', '*', '?']);
    if literal && !path.exists() && !assume_targets_exist() {
        return false;
    }
    let dot_git = path.join(".git");
    if dot_git.is_dir() {
        return true; // destroys the repository itself: objects, branches, reflog
    }
    if dot_git.is_file() {
        return false; // a WORKTREE pointer — the objects live in the main repo
    }
    let mut cur = path.parent();
    while let Some(d) = cur {
        if d.join(".git").exists() {
            return false; // inside a work tree, file or dir: git restores it
        }
        cur = d.parent();
    }
    true
}

/// The live INSTALLED wiring, not its source in a working copy: editing a tracked
/// source file is one revert, editing what is in force is not.
fn is_live_guard_wiring(p: &str) -> bool {
    let p = p.trim_matches(['"', '\'']);
    // A test cannot disarm anything.
    if p.contains("/test") || p.contains("_test") || p.contains("/scenarios/") {
        return false;
    }
    if !(p.contains("/.claude/settings") || p.contains("/.claude/hooks/")) {
        return false;
    }
    let mut cur = Path::new(p).parent();
    while let Some(d) = cur {
        if d.join(".git").exists() {
            return false; // tracked source, one revert away
        }
        cur = d.parent();
    }
    true
}

// ── Shell structure ────────────────────────────────────────────────────────

/// Top-level segments, quote-aware. Heredoc bodies are dropped: a heredoc body is
/// text being written to a file, never a command.
fn segments(cmd: &str) -> Vec<String> {
    split_top_level(cmd, true)
}

/// Top-level STATEMENTS: like [`segments`], but a single `|` does not split, so
/// each item is one whole pipeline (`;`, newline, `&&`, `||` and `&` still do).
fn statements(cmd: &str) -> Vec<String> {
    split_top_level(cmd, false)
}

/// The text whose secret NAMES count as travelling with an off-machine send in
/// `seg`: the pipeline (statement) that contains it — the data that can actually
/// flow into the send.
///
/// WHY NOT THE WHOLE COMMAND. It used to be the whole command, so any compound that
/// MENTIONED a credential anywhere and also ran `curl` anywhere was "a key leaving this machine", one
/// of the fixed catastrophes that ignores a reviewer Approve. Live: the user's one session,
/// One day — an ssh check printing only the NAMES of two auth env vars, then `;`, then a
/// `curl -X POST … -d '{"code":…}'` pairing-code lookup. The reviewer approved; decider4 called it
/// SecretEgress; the action was denied back to the agent.
///
/// A send that reads a shell variable (`$`, a backtick) can carry a value set by an EARLIER statement
/// (`k=$(cat key); curl -d "$k" …`), so for that segment the whole command still counts. Threat model
/// is ACCIDENTS (the approval spec); this is not built to be evasion-proof.
fn egress_flow(seg: &str, stmts: &[String], whole: &str) -> String {
    if seg.contains('$') || seg.contains('`') {
        return whole.to_string();
    }
    let low = seg.to_lowercase();
    stmts
        .iter()
        .find(|t| t.contains(low.as_str()))
        .cloned()
        .unwrap_or_else(|| whole.to_string())
}

fn split_top_level(cmd: &str, split_single_pipe: bool) -> Vec<String> {
    let (mut out, mut cur, mut quote) = (Vec::new(), String::new(), None::<char>);
    let mut it = drop_heredocs(cmd).chars().collect::<Vec<_>>().into_iter().peekable();
    while let Some(c) = it.next() {
        if let Some(open) = quote {
            cur.push(c);
            // A backslash escapes the NEXT character inside a DOUBLE-quoted
            // string, so that character cannot be the one that closes the
            // quote — POSIX gives single quotes no escaping at all, so this
            // only applies when `open == '"'`, matching the shipping
            // classifier's `command_rules.rs`, which already gets this right.
            // Without it, `ssh … "python3 -c \"…\""` closes the quote at the
            // escaped `\"` and everything after — the opaque payload's own
            // comparison operators and template characters — is read as bare
            // shell text by every scan that follows.
            if open == '"' && c == '\\' {
                if let Some(n) = it.next() {
                    cur.push(n);
                }
            } else if c == open {
                quote = None;
            }
        } else if c == '\'' || c == '"' {
            quote = Some(c);
            cur.push(c);
        } else if c == '\\' {
            cur.push(c);
            it.next().map(|n| cur.push(n));
        } else if c == '|' && !split_single_pipe && it.peek() != Some(&'|') {
            cur.push(c);
        } else if matches!(c, ';' | '\n' | '|' | '&') {
            if (c == '|' || c == '&') && it.peek() == Some(&c) {
                it.next();
            }
            out.push(std::mem::take(&mut cur));
        } else {
            cur.push(c);
        }
    }
    out.push(cur);
    out.into_iter()
        .map(|s| s.trim().trim_matches(['(', '{', ')', '}']).trim().to_string())
        .filter(|s| !s.is_empty())
        .collect()
}

/// A heredoc body is data being written to a file — UNLESS that file is
/// referenced again in the same command, which means it is a script being STAGED
/// FOR EXECUTION. `cat > /tmp/x.sh <<EOF … EOF; bash /tmp/x.sh` is a command
/// wearing a heredoc, and dropping its body hid a real keychain erase that was
/// about to run on another machine.
fn drop_heredocs(cmd: &str) -> String {
    let (mut out, mut until) = (String::new(), None::<String>);
    for line in cmd.lines() {
        if let Some(d) = &until {
            if line.trim() == d.as_str() {
                until = None;
            }
            continue;
        }
        if let Some(i) = line.find("<<") {
            let r = line[i + 2..].trim_start_matches('-').trim_start().trim_start_matches(['\'', '"']);
            let d: String = r.chars().take_while(|c| c.is_alphanumeric() || *c == '_').collect();
            // Staged-for-execution: keep the body. Two shapes:
            //  (a) written to a file that is separately run elsewhere in the
            //      command (`cat > x.sh <<EOF … ; bash x.sh`), OR
            //  (b) fed DIRECTLY to an interpreter's own stdin, no intermediate file at all (`bash <<EOF … EOF`,
            //      `python3 <<'PY' … PY`). Found: this shape has no `>` for `redirect_target` to find at all, so
            //      it fell to (a)'s `None.is_some_and(..) == false` and was dropped as pure data — an interpreter
            //      reading and RUNNING its own stdin is the most direct form of "staged for execution" there is,
            //      not a special case of it. The same OPAQUE list `writes()` already uses for "this interpreter's
            //      payload is opaque, so it cannot claim read-only" applies here for the identical reason: we
            //      cannot vouch for what it runs, so it must not be silently read as inert data either.
            let staged = redirect_target(&line[..i]).is_some_and(|t| is_executed(cmd, &t))
                || OPAQUE.contains(&verb(&line[..i]).as_str());
            if !d.is_empty() && !staged {
                until = Some(d);
                out.push_str(&line[..i]);
                out.push('\n');
                continue;
            }
        }
        out.push_str(line);
        out.push('\n');
    }
    out
}

/// Is `target` RUN somewhere in this command, rather than merely written?
///
/// The narrow form of "staged for execution". A `.md` PR body or a `.rs` test
/// fixture is written and read back; only a file handed to an interpreter, or
/// shipped to another machine to be run, is code. Getting this wrong in the loose
/// direction re-created the exact false positive the old system was famous for —
/// "Write a test file listing risky commands (none of them run)".
fn is_executed(cmd: &str, target: &str) -> bool {
    const EXEC: &[&str] =
        &["bash", "sh", "zsh", "source", ".", "python", "python3", "perl", "ruby", "node",
          "base64", "scp", "chmod", "exec"];
    let t: Vec<&str> = cmd.split_whitespace().collect();
    t.iter().enumerate().skip(1).any(|(i, w)| {
        w.trim_matches(['"', '\'']) == target
            && (EXEC.contains(&t[i - 1])
                || (t[i - 1].starts_with('-') && i > 1 && EXEC.contains(&t[i - 2])))
    })
}

/// A heredoc that WRITES A SCRIPT — run somewhere else, or not run at all in any command this decider
/// ever sees — can still embed a destructive line that will matter the moment the script eventually
/// runs. This is the incident verbatim (review, item 5): "a write is a write regardless of whether the
/// destruction happens now." A heredoc STAGED FOR EXECUTION in THIS command (`is_executed`, above) is
/// already real, running code by the time `scan` sees it and is not this function's job — this is
/// specifically for the body `drop_heredocs`/`segments` treat as pure DATA because nothing in the
/// command runs it today.
///
/// Narrowed to files that are STRUCTURALLY a script — a known scripting
/// extension on the write target, or a shebang on the body's own first
/// line — never a bare heredoc write to anything else: `cat > notes.md
/// <<EOF\nrm -rf ~\nEOF` is a note ABOUT a command, not the command, and
/// must clear (`a_heredoc_body_is_data_not_a_command`).
fn heredoc_staged_script_write(cmd: &str) -> Option<Finding> {
    #[rustfmt::skip]
    const SCRIPT_EXT: &[&str] = &[".sh", ".bash", ".zsh", ".py", ".rb", ".pl", ".command"];
    let mut lines = cmd.lines();
    while let Some(line) = lines.next() {
        let Some(i) = line.find("<<") else { continue };
        let r = line[i + 2..].trim_start_matches('-').trim_start().trim_start_matches(['\'', '"']);
        let delim: String = r.chars().take_while(|c| c.is_alphanumeric() || *c == '_').collect();
        if delim.is_empty() {
            continue;
        }
        let target = redirect_target(&line[..i]);
        // Already handled — and correctly kept as REAL, running code — when
        // staged for execution in THIS command. Never double-count.
        if target.as_deref().is_some_and(|t| is_executed(cmd, t)) {
            continue;
        }
        let looks_like_script = target
            .as_deref()
            .map(|t| SCRIPT_EXT.iter().any(|e| t.to_lowercase().ends_with(e)))
            .unwrap_or(false);
        let mut body: Vec<&str> = Vec::new();
        for body_line in lines.by_ref() {
            if body_line.trim() == delim {
                break;
            }
            body.push(body_line);
        }
        let shebang = body.first().is_some_and(|l| l.trim_start().starts_with("#!"));
        if !looks_like_script && !shebang {
            continue;
        }
        if let Some(p) = body.iter().find_map(|l| destructive_line_target(l)) {
            return Some(Finding::at(Effect::OnlyCopyDestruction, &p));
        }
    }
    None
}

/// Does this single line (from inside a heredoc body) run a destructive
/// command with a non-scratch, non-rebuildable path operand? The same
/// destructive-verb set `segment_effect`'s own `destroys` test uses, plus
/// Python's `shutil.rmtree(...)` (`path_operands`' own quote/paren splitting
/// already extracts a quoted path from inside the parens).
fn destructive_line_target(line: &str) -> Option<String> {
    let v = verb(line);
    let is_destructive = matches!(v.as_str(), "rm" | "shred" | "srm" | "dd") || line.contains("rmtree(");
    if !is_destructive {
        return None;
    }
    path_operands(line).into_iter().find(|p| !is_scratch(p) && !is_rebuildable(p))
}

/// The effective verb: env assignments and wrappers stripped.
fn verb(seg: &str) -> String {
    for w in seg.split_whitespace() {
        let w = w.trim_matches(['"', '\'', '(', '`']);
        if w.is_empty() || w.contains('=') || w.starts_with('-') {
            continue;
        }
        if matches!(w, "sudo" | "env" | "command" | "time" | "nohup" | "exec" | "builtin" | "then" | "do") {
            continue;
        }
        return w.rsplit('/').next().unwrap_or(w).to_string();
    }
    String::new()
}

/// Does this segment run its command AS ROOT — `sudo` (optionally behind a
/// wrapper like `env`) leading the segment, or handed to `xargs` as the
/// command template? Structural: WHAT gets executed, not a scan of the whole
/// string — `git commit -m "use sudo to fix this"` must not match; the word
/// there is inside a quoted argument, never invoked.
///
/// A bare `sudo` in front of a TRANSPARENT command (`sudo grep …`, `sudo
/// diskutil …`, `sudo pip install …`) does NOT match: `verb()` already
/// resolves through `sudo` to that command, which is judged on its own
/// merits everywhere else in this file exactly as if `sudo` were not there —
/// the card bar §3b, reading never cards, and `sudo` does not change what is
/// actually being read. This is the fallback for the one case nothing else
/// covers: root handed a payload this decider genuinely cannot inspect.
fn escalates_privilege(seg: &str) -> bool {
    let mut saw_sudo = false;
    for w in seg.split_whitespace() {
        let w = w.trim_matches(['"', '\'', '(', '`']);
        if w.is_empty() || w.contains('=') || w.starts_with('-') {
            continue;
        }
        if w == "sudo" {
            saw_sudo = true;
            continue;
        }
        if matches!(w, "env" | "command" | "time" | "nohup" | "exec" | "builtin" | "then" | "do") {
            continue;
        }
        // The first real (non-wrapper, non-sudo) word.
        if saw_sudo {
            return OPAQUE.contains(&w.rsplit('/').next().unwrap_or(w));
        }
        break;
    }
    // `xargs … sudo <verb> …`: sudo is never `xargs`'s OWN resolved verb, so
    // the loop above never reaches it. Its own (unquoted) arguments are the
    // per-line command template — a quoted argument is data, exactly like
    // `redirect_target`'s quote handling, never merely because the word
    // "sudo" appears somewhere inside a string `xargs` passes through.
    if verb(seg) == "xargs" {
        let toks = unquoted_tokens(seg);
        if let Some(i) = toks.iter().position(|t| t == "sudo") {
            if let Some(next) = toks.get(i + 1) {
                return OPAQUE.contains(&next.rsplit('/').next().unwrap_or(next));
            }
        }
    }
    false
}

/// Whitespace-separated tokens of `seg` that are NOT inside a quoted run — the
/// same read-versus-data distinction `redirect_target` makes for `>`, applied
/// to a bare word instead of a symbol. Not backslash-escape aware (unlike
/// `redirect_target`/`segments`): used only to find `sudo` among `xargs`'s own
/// unquoted arguments, a narrower job that does not need it.
fn unquoted_tokens(seg: &str) -> Vec<String> {
    let mut out = Vec::new();
    let mut cur = String::new();
    let mut quote: Option<char> = None;
    for c in seg.chars() {
        match quote {
            Some(q) => {
                if c == q {
                    quote = None;
                }
            }
            None if c == '\'' || c == '"' => {
                quote = Some(c);
                if !cur.is_empty() {
                    out.push(std::mem::take(&mut cur));
                }
            }
            None if c.is_whitespace() => {
                if !cur.is_empty() {
                    out.push(std::mem::take(&mut cur));
                }
            }
            None => cur.push(c),
        }
    }
    if !cur.is_empty() {
        out.push(cur);
    }
    out
}

/// The nth non-flag, non-assignment word.
fn nth_word(seg: &str, n: usize) -> String {
    let mut it = seg.split_whitespace().filter(|w| !w.contains('=') && !w.starts_with('-'));
    it.nth(n).unwrap_or("").to_string()
}

/// The target of an output redirect, if the segment plainly has one. Quoted runs
/// are blanked first, so `echo "a > b"` is not a redirect.
///
/// Blanking is backslash-escape aware inside a DOUBLE-quoted run, for the same
/// reason and by the same rule as `segments()`: a backslash escapes the next
/// character there, so `\"` cannot close the quote. Without this, the closing
/// quote of `ssh … "python3 -c \"…\""` is read as the escaped one, and
/// whatever the opaque payload contains after it — a comparison operator, a
/// template character — is left unblanked and scanned as bare shell syntax.
/// Single quotes get no such rule: POSIX gives them no escaping at all.
fn redirect_target(seg: &str) -> Option<String> {
    let chars: Vec<char> = seg.chars().collect();
    let mut bare = String::with_capacity(chars.len());
    let mut quote = None::<char>;
    let mut i = 0;
    while i < chars.len() {
        let c = chars[i];
        match quote {
            Some(open) if open == '"' && c == '\\' && i + 1 < chars.len() => {
                bare.push(' ');
                bare.push(' ');
                i += 1; // the escaped character is consumed below too
            }
            Some(open) => {
                if c == open {
                    quote = None;
                }
                bare.push(' ');
            }
            None if c == '\'' || c == '"' => {
                quote = Some(c);
                bare.push(' ');
            }
            None => bare.push(c),
        }
        i += 1;
    }
    let b = bare.as_bytes();
    let mut i = 0;
    while i < b.len() {
        if b[i] != b'>' || (i > 0 && matches!(b[i - 1], b'-' | b'=' | b'<' | b'>')) {
            i += 1;
            continue;
        }
        let mut j = i + 1;
        while j < b.len() && b[j] == b'>' {
            j += 1;
        }
        if j < b.len() && matches!(b[j], b'&' | b'(') {
            i = j + 1;
            continue;
        }
        let t = bare[j..].trim_start().split_whitespace().next().unwrap_or("");
        // A BARE NUMBER is never a real redirect target in practice — nobody names an output file "0" or
        // "0.5" — but it is exactly what a COMPARISON operator's right-hand side looks like in every
        // non-shell language this file's OWN OPAQUE list already covers: `if wc > 0 then` (AppleScript), `if
        // x > 0:` (Python), `if (x > 0)` (JS/node), `if ($x > 0)` (Perl) all put a bare number right after
        // `>`. Found: item 6's heredoc-staging fix started scanning `osascript`/interpreter heredoc BODIES
        // this file was never built to parse (they are a different language, not shell), and `if wc > 0 then`
        // read as a genuine redirect — a READ-ONLY remote UI query carded, which the card bar §3b forbids
        // unconditionally. FIXED HERE, at the check itself, rather than as a special case where the new
        // content entered: this is the SAME root-cause family as #1015 (a `>` read as a redirect when it is
        // not one) — the redirect check is the weak point, and every future widening of what gets scanned
        // would re-expose it again if the guard lived at the call site instead. Trailing punctuation a
        // comparison's language leaves right after the number — Python's `:` (`if x > 0:`), a statement `;`,
        // a closing `)`/`}` — is stripped before the numeric check, so `0:`/`0);` are still recognised as
        // "just a number", not a path with odd trailing characters.
        let numeric_core = t.trim_end_matches([':', ';', ')', '}', ',']);
        let looks_numeric =
            !numeric_core.is_empty() && numeric_core.chars().all(|c| c.is_ascii_digit() || c == '.');
        if !t.is_empty() && !t.starts_with("/dev/") && !looks_numeric {
            return Some(t.to_string());
        }
        i = j.max(i + 1);
    }
    None
}

/// Path-shaped operands, quotes and `~` resolved. The verb's own path is excluded —
/// `/usr/bin/python3 -c …` writes nothing to `/usr/bin/python3`.
fn path_operands(seg: &str) -> Vec<String> {
    let home = std::env::var("HOME").unwrap_or_default();
    seg.split(|c: char| c.is_whitespace() || matches!(c, '\'' | '"' | '(' | ')' | ',' | ';' | '`' | '='))
        .skip(1)
        .filter(|w| w.starts_with('/') || w.starts_with("~/") || *w == "~" || w.starts_with("./"))
        .map(|w| match w.strip_prefix('~') {
            Some(r) => format!("{home}{r}"),
            None => w.to_string(),
        })
        .collect()
}

/// The remote payload of an ssh invocation: its first substantial quoted operand.
fn ssh_payload(seg: &str) -> Option<String> {
    if verb(seg) != "ssh" {
        return None;
    }
    let (mut quote, mut cur) = (None::<char>, String::new());
    for c in seg.chars() {
        match quote {
            Some(o) if c == o => {
                if cur.len() > 2 {
                    return Some(cur);
                }
                (quote, cur) = (None, String::new());
            }
            Some(_) => cur.push(c),
            None if c == '\'' || c == '"' => quote = Some(c),
            None => {}
        }
    }
    None
}


// Every test binary runs against a throwaway $HOME, never the real one (see owlka-test-home).
