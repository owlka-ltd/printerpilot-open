//! DESTROYING OR TRUNCATING THE ONLY COPY OF A LIVE CREDENTIAL.
//!
//! ## The hole this closes
//!
//! [`crate::patterns::DESTRUCTIVE_RM_REAL_PATH_RE`] — the disk-wipe floor — requires a RECURSIVE
//! signal **and** a FORCE signal in the same flag region. So it reads `rm -rf ~/x` and nothing else.
//! Measured against the live gate, replaying through `owlka-approval-pipeline`'s `gate_replay` against
//! `main` at `588a7a88`, every one of these ran with no card and no reviewer escalation:
//!
//! ```text
//! rm -f  ~/.claude/.credentials.json            silent
//! rm -f  $HOME/.claude/.credentials.json        silent
//! rm -r  ~/.claude                              silent   (only -r: no force flag)
//! rm -r  ~/Library/Keychains                    silent
//! mv     ~/.claude/.credentials.json /tmp/x     silent
//! > $HOME/.claude/.credentials.json             silent   (truncating redirect)
//! security delete-generic-password -s …         silent
//! security delete-keychain login.keychain-db    silent
//! ```
//!
//! Losing the credential store logs the owner out of everything and cannot be undone from this
//! machine. It is also the estate's oldest wound: the incident, where a live refresh token sat
//! untracked in a project folder for twelve hours, is why the credential rules exist at all.
//!
//! ## Why this is a CATEGORY and not another `rm` flag
//!
//! Patching `-f` alone would leave `-r`, `mv`, `shred`, the truncating redirect and
//! the keychain verbs behind, and the next reader would patch one of those. This
//! module asks a different question: **does this segment DESTROY or TRUNCATE
//! something that is the live credential store?** The destructive act and the
//! liveness of the target are two independent tests, so a new spelling of either
//! is one entry in one list, not a new rule.
//!
//! ## The distinction that keeps it quiet: LIVENESS BY RESOLUTION
//!
//! Deleting a credentials file in a temp directory or a test fixture is routine and
//! must stay silent. That distinction is **in the code, not in a comment**:
//! [`live_credential_store`] resolves the operand — expanding `~`/`$HOME`,
//! normalising `..`, then canonicalising as much of it as exists — and answers only
//! for a path that lands EXACTLY on one of the live stores in [`live_stores`].
//! `/tmp/fixture/.claude/.credentials.json` resolves to itself, matches nothing, and
//! is silent. The same file under the process's real `HOME` matches and cards.
//!
//! Liveness is therefore a property of where the path RESOLVES, never of how it is
//! SPELLED — the same correction `live_wiring` made for the gate-family paths, and
//! it reuses that module's `HOME` so the two cannot disagree about which home this
//! process has.
//!
//! ## Threat model, stated so this is not reviewed against one it never claimed
//!
//! **It stops accidents. It is not evasion-proof and does not try to be.** An agent
//! that wants to hide a credential delete can compute the path at run time, and
//! nothing lexical will see that. Two residues are known and deliberate:
//!
//! * **A RELATIVE operand is never live.** `cd ~/.claude && rm .credentials.json`
//!   is not caught. The classifier has no cwd, and `live_wiring`'s module header
//!   records the measurement that declined resolving one from the command (6 cards
//!   across a 256-command corpus, for the most safety-critical classification in
//!   the gate). Erring toward "live" here would card every fixture named
//!   `.credentials.json` in every worktree, which is the over-carding this module
//!   must not cause.
//! * **A computed or variable path is never live.** `rm -f "$CRED"` resolves to
//!   nothing this module can name.
//!
//! ## It can only ever ADD a card
//!
//! Every path through this module returns either `Some(reason)` (card) or `None`
//! (the gate behaves exactly as it does today). Nothing here is consulted to
//! auto-approve, nothing here can make an existing floor stop firing, and the
//! predicate is ORed into the two floors rather than replacing a row in either.
//! Pinned structurally by `old_true_implies_new_true` in this module's tests, which
//! evaluates the OLD floor predicate and requires every command it carded to still
//! card.

use std::path::{Path, PathBuf};

use super::command_rules::{
    redirect_targets, shell_tokens, shell_verb, split_shell_segments,
    transparent_wrapper_payload_result, WrapperPayload,
};
use super::live_wiring;

/// Verbs that DESTROY their path operands outright.
///
/// `rm` is here with NO flag condition at all, which is the point: the flags decide
/// how much is destroyed, never whether. `unlink` takes one file, `shred`/`srm`
/// overwrite before unlinking.
const DESTROY_VERBS: &[&str] = &["rm", "unlink", "shred", "gshred", "srm"];

/// Verbs that destroy the credential AT ITS LIVE LOCATION by moving it elsewhere.
/// Only the SOURCE operands count — a `mv` whose DESTINATION is the live store is a
/// write into place (how a re-auth lands a fresh token), not a destruction.
const MOVE_AWAY_VERBS: &[&str] = &["mv"];

/// Keychain subcommands of `security(1)` that destroy a stored credential.
const SECURITY_DELETE_SUBCOMMANDS: &[&str] = &[
    "delete-generic-password",
    "delete-internet-password",
    "delete-certificate",
    "delete-identity",
    "delete-keychain",
];

/// What was found to be destroyed. Carried so the card names the store rather than
/// the verb.
#[derive(Debug, Clone, PartialEq, Eq)]
pub(crate) enum CredentialStore {
    /// A live credential FILE, resolved.
    File(PathBuf),
    /// The login keychain, reached through `security(1)` rather than through a path.
    Keychain,
}

/// TRUE iff `cmd` destroys or truncates the only copy of a live credential.
///
/// ORed into [`crate::patterns::is_catastrophe_card_command`] and into the
/// classifier's safety-net floor, exactly as `ssh_scp_requires_card` and
/// `printer_hard_stop_requires_card` are, so the two floors stay one set.
/// **This predicate can only ever ADD a card**: it has no branch that returns
/// "safe" and nothing consults it to auto-approve.
pub fn credential_destruction_requires_card(cmd: &str) -> bool {
    credential_destruction_reason(cmd).is_some()
}

/// WHY [`credential_destruction_requires_card`] fires — the store that would be
/// destroyed, named — or `None` when nothing live is destroyed.
///
/// THE ONE IMPLEMENTATION; the bool is a thin `.is_some()` over it. A second copy
/// that only produced explanations would drift, and this feeds the strongest floor
/// in the gate.
pub(crate) fn credential_destruction_reason(cmd: &str) -> Option<String> {
    let home = live_wiring::process_home();
    for raw_seg in split_shell_segments(cmd) {
        // Unpeel `sudo`, `env X=1`, `nohup timeout 5 …` through the ONE table this
        // repo uses to answer "what will actually run", so a wrapper added there is
        // covered here automatically. `Unresolvable` falls back to the RAW segment,
        // so an unparseable wrapper can only make this look harder, never softer.
        let seg = match transparent_wrapper_payload_result(&raw_seg) {
            WrapperPayload::Resolved(inner) => inner,
            WrapperPayload::NoPayload | WrapperPayload::Unresolvable => raw_seg.clone(),
        };
        if let Some(store) = segment_destroys_a_live_credential(&seg, home.as_deref()) {
            return Some(match store {
                CredentialStore::Keychain => {
                    "it deletes a credential from the login keychain, which is the only copy \
                     — every sign-in that uses it is lost and cannot be restored from this Mac"
                        .to_string()
                }
                CredentialStore::File(p) => format!(
                    "it destroys or empties {}, which is the live credential store — \
                     the owner is signed out of everything and it cannot be restored from this Mac",
                    p.display()
                ),
            });
        }
    }
    None
}

/// The two independent tests, applied to ONE top-level segment: is the act
/// destructive, and is the thing it acts on the live store?
fn segment_destroys_a_live_credential(seg: &str, home: Option<&str>) -> Option<CredentialStore> {
    let tokens = shell_tokens(seg.trim());
    let verb = tokens
        .first()
        .map(|t| shell_verb(t))
        .map(|v| v.rsplit('/').next().unwrap_or(&v).to_string())
        .unwrap_or_default();

    // (A) A TRUNCATING redirect onto the live store. `>` empties the file; `>>`
    //     appends and is not this rule's business. Checked on EVERY redirect in the
    //     segment, not the first — a token that may be half the answer has been read
    //     as the whole answer four times in this codebase already.
    for target in redirect_targets(seg) {
        if target.appends {
            continue;
        }
        if let Some(store) = live_credential_store(&target.token, home) {
            return Some(store);
        }
    }

    // (B) `security(1)` keychain deletes.
    if verb == "security" {
        if let Some(store) = security_delete_store(&tokens, home) {
            return Some(store);
        }
    }

    // (C) A destroy verb, or a move whose SOURCE is the live store.
    let destroys = DESTROY_VERBS.contains(&verb.as_str());
    let moves_away = MOVE_AWAY_VERBS.contains(&verb.as_str());
    if !destroys && !moves_away {
        return None;
    }
    let recursive = destroys && tokens.iter().any(|t| is_recursive_flag(t));
    let operands: Vec<&String> = tokens
        .iter()
        .skip(1)
        .filter(|t| !t.starts_with('-'))
        .collect();
    // For `mv`, the LAST operand is the destination: moving something ONTO the live
    // store is a write into place, not a destruction of the only copy.
    let sources: &[&String] = if moves_away && operands.len() > 1 {
        &operands[..operands.len() - 1]
    } else {
        &operands[..]
    };
    for operand in sources {
        if let Some(store) = live_credential_store(operand, home) {
            return Some(store);
        }
        // A RECURSIVE delete of a DIRECTORY that holds the live store takes the
        // credential with it. `rm -r ~/.claude` and `rm -r ~/Library/Keychains` are
        // the measured shapes; both were silent because neither carries a force
        // flag. Only ancestors count, and only when the delete is recursive — a
        // non-recursive `rm ~/.claude` cannot remove a directory.
        if recursive {
            if let Some(store) = live_store_under(operand, home) {
                return Some(store);
            }
        }
    }
    None
}

/// `-r`, `-R`, `-rf`, `--recursive`: any flag token carrying a recursive signal.
fn is_recursive_flag(tok: &str) -> bool {
    if tok == "--recursive" {
        return true;
    }
    if !tok.starts_with('-') || tok.starts_with("--") {
        return false;
    }
    tok.chars().skip(1).any(|c| c == 'r' || c == 'R')
}

/// A `security(1)` invocation that deletes a stored credential, or `None`.
///
/// An EXPLICIT keychain-file operand is how a fixture spells itself
/// (`security delete-keychain /tmp/test.keychain`), so when one is present it
/// decides: the call cards only if that file is a live keychain. With no explicit
/// keychain the command acts on the user's default keychain, which IS the live one.
fn security_delete_store(tokens: &[String], home: Option<&str>) -> Option<CredentialStore> {
    let sub = tokens.get(1)?;
    if !SECURITY_DELETE_SUBCOMMANDS.contains(&sub.as_str()) {
        return None;
    }
    let keychain_operands: Vec<&String> = tokens
        .iter()
        .skip(2)
        .filter(|t| {
            !t.starts_with('-') && (t.ends_with(".keychain") || t.ends_with(".keychain-db"))
        })
        .collect();
    if keychain_operands.is_empty() {
        return Some(CredentialStore::Keychain);
    }
    // A BARE keychain name (`login.keychain-db`, no slash) is resolved by `security`
    // against the user's keychain search list, i.e. the live one.
    for operand in keychain_operands {
        if !operand.contains('/') {
            return Some(CredentialStore::Keychain);
        }
        if live_credential_store(operand, home).is_some() {
            return Some(CredentialStore::Keychain);
        }
    }
    None
}

/// The live credential stores on this machine, as resolved absolute paths.
///
/// Derived from `HOME` and `CLAUDE_CONFIG_DIR` rather than written down as literals,
/// so a customer whose home is anywhere is covered and a fixture under a temp root
/// is not.
///
/// ## Why Owlka's own container is reached through the ENVIRONMENT, not a literal
///
/// Owlka's sessions run `claude` against an isolated config dir and export
/// `CLAUDE_CONFIG_DIR` at it; every child of the gate — investigator, grader,
/// reviewer legs — carries it (see `claude_proxy.rs`, where a child that LOST the
/// variable read the wrong keychain item and reported "Not logged in"). So the
/// variable is the live answer on the path that matters.
///
/// The first cut ALSO hardcoded `Library/Application Support/com.owlka.desktop/
/// claude-config/.credentials.json` as a belt-and-braces fallback. That tripped
/// TESTISO-4 (`app_state::testiso4_tests::only_the_one_resolver_constructs_the_app_
/// support_path`), which allows exactly ONE constructor of that container and had
/// six dead exemptions deleted from it for being claims nobody checked. Adding a
/// seventh was the wrong answer twice over: the guard is right that the container
/// has one owner, and a path literal is a fact with an expiry date nobody sets —
/// the exact failure the infrastructure rule records for the Mac mini's Tailscale
/// address. Resolution from the environment has no expiry date.
///
/// Residue, stated: a gate process with `CLAUDE_CONFIG_DIR` unset does not cover
/// that container. `<home>/.claude/.credentials.json` and the login keychain are
/// covered from `HOME` regardless, so the default store is never uncovered.
fn live_stores(home: Option<&str>) -> Vec<PathBuf> {
    let mut out: Vec<PathBuf> = Vec::new();
    let mut push = |p: PathBuf| {
        let resolved = resolve_deepest_existing(&p);
        if !out.contains(&resolved) {
            out.push(resolved);
        }
    };
    if let Ok(dir) = std::env::var("CLAUDE_CONFIG_DIR") {
        if !dir.is_empty() {
            push(Path::new(&dir).join(".credentials.json"));
        }
    }
    if let Some(h) = home.filter(|h| !h.is_empty()) {
        let home = Path::new(h);
        push(home.join(".claude/.credentials.json"));
        push(home.join("Library/Keychains/login.keychain-db"));
    }
    out
}

/// The directories that HOLD a live store — the parents of [`live_stores`].
///
/// Derived from the store list rather than listed separately, so a store added above
/// gets its directory covered in the same edit and the two cannot drift.
fn live_store_dirs(home: Option<&str>) -> Vec<PathBuf> {
    let mut out: Vec<PathBuf> = Vec::new();
    for store in live_stores(home) {
        if let Some(parent) = store.parent() {
            let parent = parent.to_path_buf();
            if !out.contains(&parent) {
                out.push(parent);
            }
        }
    }
    out
}

/// `Some` iff `operand` resolves onto a live credential store.
///
/// This is the whole live-versus-fixture distinction. A relative operand returns
/// `None` — see the module header for the measurement behind declining to guess a
/// cwd — and so does any path that resolves anywhere else.
fn live_credential_store(operand: &str, home: Option<&str>) -> Option<CredentialStore> {
    let resolved = resolve_operand(operand, home)?;
    let keychain_dir = home.map(|h| Path::new(h).join("Library/Keychains"));
    for store in live_stores(home) {
        if resolved == store {
            if keychain_dir.as_deref() == store.parent() {
                return Some(CredentialStore::Keychain);
            }
            return Some(CredentialStore::File(resolved));
        }
    }
    None
}

/// `Some` iff `operand` resolves onto a DIRECTORY that holds a live store, so a
/// recursive delete of it would take the credential too.
fn live_store_under(operand: &str, home: Option<&str>) -> Option<CredentialStore> {
    let resolved = resolve_operand(operand, home)?;
    for dir in live_store_dirs(home) {
        if resolved == dir || dir.starts_with(&resolved) {
            return Some(CredentialStore::File(dir));
        }
    }
    None
}

/// Expand `~`/`$HOME`, normalise `.`/`..`, require the result to be absolute, then
/// canonicalise as much of it as exists.
///
/// The expansion prefixes and the deepest-existing walk deliberately mirror
/// `live_wiring`'s, because both answer the same question — "which file on this
/// machine is this string?" — and a second, subtly different resolver would be the
/// drift this module exists to avoid. A path carrying an unexpanded variable
/// (`$CRED`) is not absolute after expansion, or resolves to a literal that matches
/// no store; either way it returns `None`, which is the stated residue.
fn resolve_operand(operand: &str, home: Option<&str>) -> Option<PathBuf> {
    let normalised = super::lexically_normalise(operand.trim_matches(|c| c == '"' || c == '\''));
    let expanded = match home {
        Some(h) => {
            let h = h.trim_end_matches('/');
            let mut out = None;
            for prefix in ["~/", "$HOME/", "${HOME}/"] {
                if let Some(rest) = normalised.strip_prefix(prefix) {
                    out = Some(format!("{h}/{rest}"));
                    break;
                }
            }
            match out {
                Some(v) => v,
                None if normalised == "~" || normalised == "$HOME" || normalised == "${HOME}" => {
                    h.to_string()
                }
                None => normalised,
            }
        }
        None => normalised,
    };
    if !expanded.starts_with('/') {
        return None;
    }
    Some(resolve_deepest_existing(Path::new(&expanded)))
}

/// Canonicalise as much of `path` as exists and re-append the rest, so a store that
/// does not exist yet still resolves and a symlinked config dir resolves to its
/// target. Same shape as `live_wiring::resolve_deepest_existing`, for the same
/// reason: the link is always in the part that IS real.
fn resolve_deepest_existing(path: &Path) -> PathBuf {
    let mut tail: Vec<std::ffi::OsString> = Vec::new();
    let mut cursor = path.to_path_buf();
    loop {
        if let Ok(canon) = cursor.canonicalize() {
            let mut out = canon;
            for seg in tail.iter().rev() {
                out.push(seg);
            }
            return out;
        }
        let Some(name) = cursor.file_name().map(|s| s.to_os_string()) else {
            return path.to_path_buf();
        };
        tail.push(name);
        if !cursor.pop() {
            return path.to_path_buf();
        }
    }
}

