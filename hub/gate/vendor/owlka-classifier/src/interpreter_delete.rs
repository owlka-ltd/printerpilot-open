//! INTERPRETER DELETES — a delete written in Python, Perl, Ruby or JavaScript
//! reaches the same guard as a delete written in the shell.
//!
//! ── THE GAP THIS CLOSES ────────────────────────────────────────
//!
//! `python3 -c "import shutil;shutil.rmtree('/Users/<user>')"` deletes the whole
//! home folder. On `main` it classified as ordinary judge-candidate work
//! (`T3`, `judge=true`, `catastrophe_card=false`), so under full auto it
//! auto-approved with no card and no reviewer. `rm -rf /Users/<user>` — the same
//! act, differently spelled — trips the disk-wipe catastrophe row immediately.
//! `shutil.rmtree('/')` was worse: the shell spelling `rm -rf /` is a T2 hard
//! deny; the Python spelling was the auto-approved middle.
//!
//! The catastrophic-delete detector reached an interpreter only through the
//! PIPELINE route: [`crate::patterns::sweep_delete_kind`] pairs an upstream sweep
//! SOURCE with a downstream opaque-interpreter SINK, so a STANDALONE `python3 -c`
//! with nothing piped into it was never looked at by that detector at all.
//! `inline_interpreter_programs` covers the sibling case for SHELL interpreters
//! (`bash -c 'rm -rf …'` re-enters the shell tables and has always been caught),
//! but a Python/Perl/Ruby/JavaScript program is not shell syntax, so no shell
//! table can ever read it.
//!
//! ── THIS IS AN ACCIDENT SHAPE, NOT AN ATTACK SHAPE ──────────────────────────
//!
//! Writing `python3 -c "shutil.rmtree(path)"` is an ordinary way for an agent to
//! delete a folder. Nothing here is hardening against a hostile author: an author
//! who wanted to hide a delete would build the path at run time, and this module
//! makes no attempt to follow that (see WHERE RECOGNITION STOPS).
//!
//! ── HOW IT WORKS: TRANSLATE, THEN RE-USE THE EXISTING GUARD ─────────────────
//!
//! No new policy, no new threshold, no second list of dangerous paths. For each
//! top-level segment that is an interpreter carrying an INLINE program, the plain
//! destructive-filesystem calls with a LITERAL path argument are rendered as the
//! equivalent shell command (`rm -rf '<path>'` / `rm -f '<path>'`) and handed to
//! the SAME predicates the shell spelling hits. Consequences that fall out for
//! free, rather than being re-implemented and left to drift:
//!
//!   * `shutil.rmtree('/')`                      → `rm -rf '/'`  → T2 deny;
//!   * `shutil.rmtree('/Users/<user>')`          → the disk-wipe catastrophe card;
//!   * `shutil.rmtree('build')`                  → nothing (relative path), exactly
//!     as `rm -rf build` is nothing today;
//!   * `shutil.rmtree('/Users/<u>/p/__pycache__')` → the regenerable-cache carve-out exempts it,
//!     because `destructive_rm_real_path_trips` applies that carve-out per segment;
//!   * `os.remove('/Users/<u>/notes.txt')`       → `rm -f '…'`, which trips no
//!     catastrophe row — the shell spelling `rm /Users/<u>/notes.txt` does not
//!     either. This is what keeps routine Python file work at ZERO new cards.
//!
//! ── WHERE RECOGNITION STOPS, stated plainly ─────────────────────────────────
//!
//! This module does NOT interpret Python (or Perl, Ruby, JavaScript). It
//! recognises a fixed list of delete CALL NAMES followed by one PLAIN QUOTED
//! STRING. Everything else is unrecognised, including all of:
//!
//!   * a computed target — `shutil.rmtree(target)`, `rmtree(sys.argv[1])`,
//!     `rmtree(base + '/x')`, an f-string, `Path(a) / b`;
//!   * a loop, a comprehension, a function the program defines itself;
//!   * a delete reached through an alias (`from shutil import rmtree as nuke`);
//!   * `os.walk` + `os.remove`, `glob.glob` + a delete, `subprocess` to `rm`;
//!   * a program read from stdin (`python3 -`, `python3 -m …`, a script file).
//!
//! FAIL DIRECTION. Unrecognised means the command keeps EXACTLY today's routing:
//! `python3 -c '<anything>'` that this module does not read is still the ordinary
//! needs-judgement middle — a reviewer in assisted, the auto-approved middle in
//! full auto. That is the same place an unrecognised SHELL command goes, and it
//! is the fail direction the brief requires: nothing here can auto-approve
//! something that used to card, because the module only ever ADDS a catastrophe
//! finding. It is a pure one-way strengthening.
//!
//! ── WHY THE SHELL INTERPRETERS ARE NOT IN THIS FILE ─────────────────────────
//!
//! `sh`/`bash`/`zsh`/`ksh`/`dash`/`eval` are on the same opaque-interpreter list,
//! and they are handled CONSISTENTLY — just not here. Their `-c` operand is shell
//! syntax, and two existing mechanisms already read it: the pattern sanitizer
//! PRESERVES an exec-context quoted operand (so `bash -c "rm -rf /Users/x"` trips
//! every danger table verbatim — verified, it is `catastrophe_card=true` on
//! `main`), and `unbounded_delete_at_depth` re-enters `inline_interpreter_programs`
//! for the sweep shapes. Adding a shell arm here would duplicate a working path
//! and give it somewhere to drift to.

use once_cell::sync::Lazy;
use regex::Regex;

use crate::classifier::command_rules::{shell_tokens, shell_verb, shell_word};

/// One delete this module recognised, in the only two flavours the shell guard
/// distinguishes.
#[derive(Debug, Clone, PartialEq, Eq)]
pub(crate) struct InterpreterDelete {
    /// Does it remove a TREE (`shutil.rmtree`, `fs.rmSync{recursive}`,
    /// `FileUtils.rm_rf`, `File::Path::rmtree`) rather than one file/empty dir?
    /// Only the recursive form can reach a catastrophe row, exactly as only
    /// `rm -rf` can.
    pub(crate) recursive: bool,
    /// The literal path, verbatim from the program's string literal.
    pub(crate) path: String,
}

/// Which language a recognised inline program is written in.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum Lang {
    Python,
    Perl,
    Ruby,
    JavaScript,
}

/// `python`/`python3`/`python3.12`/`pypy3`.
static PYTHON_VERB_RE: Lazy<Regex> =
    Lazy::new(|| Regex::new(r"^(?:python|pypy)[0-9]*(?:\.[0-9]+)?$").unwrap());

/// The delete calls this module recognises, per language.
///
/// ── THE RULE FOR ADDING A ROW ───────────────────────────────────────────────
///
/// A row may only be added when the call's FIRST positional argument is the path
/// it destroys, on every overload. A call whose first argument is something else
/// (a file handle, a base directory it walks from, a pattern) would render the
/// wrong shell command and is not admissible. `recursive` must be true only when
/// the call removes a non-empty directory tree — that is the flag that decides
/// whether the synthetic command can reach a catastrophe row at all, so getting
/// it wrong in the `true` direction over-cards and in the `false` direction
/// silently loses the finding.
///
/// Names are matched WHOLE, with an optional dotted receiver, so `rmtree`,
/// `shutil.rmtree` and `Path.rmtree` all match while `my_rmtree` does not.
struct DeleteCall {
    /// The call name as written, without any receiver prefix.
    name: &'static str,
    recursive: bool,
    /// May this language write the call without parentheses (`unlink "/x"`)?
    bare_form: bool,
}

const PYTHON_DELETE_CALLS: &[DeleteCall] = &[
    // shutil — the tree deletes. `rmtree` is THE spelling of the accident this
    // module exists for.
    DeleteCall { name: "rmtree", recursive: true, bare_form: false },
    // os — single file / single empty directory. `removedirs` prunes empty
    // parents upward, which is not a tree delete of the named path.
    DeleteCall { name: "remove", recursive: false, bare_form: false },
    DeleteCall { name: "unlink", recursive: false, bare_form: false },
    DeleteCall { name: "rmdir", recursive: false, bare_form: false },
    DeleteCall { name: "removedirs", recursive: false, bare_form: false },
];

const PERL_DELETE_CALLS: &[DeleteCall] = &[
    // File::Path
    DeleteCall { name: "rmtree", recursive: true, bare_form: true },
    DeleteCall { name: "remove_tree", recursive: true, bare_form: true },
    // builtins
    DeleteCall { name: "unlink", recursive: false, bare_form: true },
    DeleteCall { name: "rmdir", recursive: false, bare_form: true },
];

const RUBY_DELETE_CALLS: &[DeleteCall] = &[
    // FileUtils tree deletes
    DeleteCall { name: "rm_rf", recursive: true, bare_form: true },
    DeleteCall { name: "rm_r", recursive: true, bare_form: true },
    DeleteCall { name: "remove_entry", recursive: true, bare_form: true },
    DeleteCall { name: "remove_entry_secure", recursive: true, bare_form: true },
    DeleteCall { name: "remove_dir", recursive: true, bare_form: true },
    // single file / empty dir
    DeleteCall { name: "rm", recursive: false, bare_form: true },
    DeleteCall { name: "rm_f", recursive: false, bare_form: true },
    DeleteCall { name: "delete", recursive: false, bare_form: true },
    DeleteCall { name: "unlink", recursive: false, bare_form: true },
];

const JS_DELETE_CALLS: &[DeleteCall] = &[
    // `fs.rmSync(p, {recursive:true})` / `fs.rm(p, {recursive:true})`. The
    // recursive flag is read from the option object — see `js_call_is_recursive`;
    // these rows carry the NON-recursive default and are upgraded there.
    DeleteCall { name: "rmSync", recursive: false, bare_form: false },
    DeleteCall { name: "rm", recursive: false, bare_form: false },
    DeleteCall { name: "rmdirSync", recursive: false, bare_form: false },
    DeleteCall { name: "rmdir", recursive: false, bare_form: false },
    DeleteCall { name: "unlinkSync", recursive: false, bare_form: false },
    DeleteCall { name: "unlink", recursive: false, bare_form: false },
    // fs-extra: `remove`/`removeSync` are ALWAYS recursive.
    DeleteCall { name: "removeSync", recursive: true, bare_form: false },
    DeleteCall { name: "remove", recursive: true, bare_form: false },
    DeleteCall { name: "emptyDirSync", recursive: true, bare_form: false },
];

fn calls_for(lang: Lang) -> &'static [DeleteCall] {
    match lang {
        Lang::Python => PYTHON_DELETE_CALLS,
        Lang::Perl => PERL_DELETE_CALLS,
        Lang::Ruby => RUBY_DELETE_CALLS,
        Lang::JavaScript => JS_DELETE_CALLS,
    }
}

/// The flags that carry the inline program, per language. Each is matched as a
/// whole token, and the program is the token AFTER it.
///
/// Deliberately NOT modelled, and therefore [`None`]: `python3 -m <module>`,
/// `python3 <script.py>`, `python3 -` (stdin), `perl <script.pl>`, `node
/// <script.js>`, and any `--` terminator. In every one of those the program is
/// somewhere the gate cannot read, so there is nothing to recognise and the
/// command keeps today's routing.
fn program_flags(lang: Lang) -> &'static [&'static str] {
    match lang {
        Lang::Python => &["-c"],
        Lang::Perl => &["-e", "-E"],
        Lang::Ruby => &["-e"],
        Lang::JavaScript => &["-e", "--eval", "-p", "--print"],
    }
}

fn lang_for_verb(verb: &str) -> Option<Lang> {
    if PYTHON_VERB_RE.is_match(verb) {
        return Some(Lang::Python);
    }
    match verb {
        "perl" => Some(Lang::Perl),
        "ruby" => Some(Lang::Ruby),
        "node" | "nodejs" | "bun" | "deno" => Some(Lang::JavaScript),
        _ => None,
    }
}

/// Pull the inline program out of one wrapper-resolved segment, if the segment is
/// an interpreter carrying one.
///
/// `--` STOPS THE SCAN. After it, every interpreter here treats the next argument
/// as a SCRIPT FILENAME, so `python3 -- -c 'print(1)'` runs a file called `-c`.
/// Claiming a payload the interpreter would never execute is a mis-parse in the
/// direction of inventing a finding, which is the one direction this module must
/// never go.
fn inline_program(segment: &str) -> Option<(Lang, String)> {
    let tokens = shell_tokens(segment);
    let verb = shell_verb(tokens.first()?);
    let lang = lang_for_verb(&verb)?;
    let flags = program_flags(lang);
    for (i, raw) in tokens.iter().enumerate().skip(1) {
        let tok = shell_word(raw);
        if tok == "--" {
            return None;
        }
        if flags.contains(&tok.as_str()) {
            let program = shell_word(tokens.get(i + 1)?);
            if program.trim().is_empty() {
                return None;
            }
            return Some((lang, program));
        }
        // The glued form `-c'…'` / `-e'…'` after quote removal is just `-cprint(1)`.
        for f in flags {
            if f.len() == 2 {
                if let Some(rest) = tok.strip_prefix(f) {
                    if !rest.is_empty() && !rest.starts_with('-') {
                        return Some((lang, rest.to_string()));
                    }
                }
            }
        }
    }
    None
}

/// Every delete this module can read out of `program`.
fn deletes_in_program(program: &str, lang: Lang) -> Vec<InterpreterDelete> {
    let mut out = Vec::new();
    let bytes = program.as_bytes();
    for call in calls_for(lang) {
        for start in call_name_positions(program, call.name) {
            let after = start + call.name.len();
            let Some((arglist, is_paren)) = argument_region(bytes, after, call.bare_form) else {
                continue;
            };
            if is_paren {
                // Paren form: the path is the first positional argument.
                let args = split_top_level_args(&arglist);
                let Some(first) = args.first() else { continue };
                let Some(path) = literal_path(first.trim(), lang) else {
                    continue;
                };
                let recursive = call.recursive
                    || (matches!(lang, Lang::JavaScript) && js_options_are_recursive(&args));
                out.push(InterpreterDelete { recursive, path });
            } else {
                // Bare form (`unlink "/x"`, `FileUtils.rm_rf '/x'`): the argument
                // is the quoted literal that starts right there. A bare form with
                // anything else after it (a variable, a list) is unrecognised.
                let Some(path) = literal_path(arglist.trim(), lang) else {
                    continue;
                };
                out.push(InterpreterDelete { recursive: call.recursive, path });
            }
        }
    }
    out
}

/// Byte offsets where `name` occurs as a WHOLE identifier — not glued to another
/// identifier character on either side. A leading `.` is fine (`shutil.rmtree`,
/// `fs.promises.rm`), because the receiver only ever narrows which library the
/// call came from, never widens what it does.
fn call_name_positions(program: &str, name: &str) -> Vec<usize> {
    let mut out = Vec::new();
    let bytes = program.as_bytes();
    let mut from = 0usize;
    while let Some(rel) = program[from..].find(name) {
        let at = from + rel;
        from = at + 1;
        let before_ok = at == 0 || !is_ident_byte(bytes[at - 1]);
        let end = at + name.len();
        let after_ok = end >= bytes.len() || !is_ident_byte(bytes[end]);
        if before_ok && after_ok {
            out.push(at);
        }
    }
    out
}

fn is_ident_byte(b: u8) -> bool {
    b.is_ascii_alphanumeric() || b == b'_'
}

/// The argument text following a call name.
///
/// Returns `(text, is_paren_form)`. For the paren form the text is everything
/// between the balanced parentheses; for the bare form it is the rest of the
/// statement. Returns [`None`] when the parentheses do not balance inside the
/// program — an unbalanced call is a program this module cannot read.
fn argument_region(bytes: &[u8], after_name: usize, bare_allowed: bool) -> Option<(String, bool)> {
    let mut i = after_name;
    while i < bytes.len() && (bytes[i] == b' ' || bytes[i] == b'\t') {
        i += 1;
    }
    if i >= bytes.len() {
        return None;
    }
    if bytes[i] == b'(' {
        let mut depth = 0i32;
        let mut j = i;
        while j < bytes.len() {
            match bytes[j] {
                b'(' | b'[' | b'{' => depth += 1,
                b')' | b']' | b'}' => {
                    depth -= 1;
                    if depth == 0 {
                        let inner = String::from_utf8_lossy(&bytes[i + 1..j]).into_owned();
                        return Some((inner, true));
                    }
                }
                _ => {}
            }
            j += 1;
        }
        return None; // unbalanced — unreadable
    }
    if bare_allowed && (bytes[i] == b'\'' || bytes[i] == b'"') {
        // Rest of the statement; `literal_path` insists it is ONE whole literal.
        let mut j = i;
        while j < bytes.len() && bytes[j] != b';' && bytes[j] != b'\n' {
            j += 1;
        }
        return Some((String::from_utf8_lossy(&bytes[i..j]).into_owned(), false));
    }
    None
}

/// Split on TOP-LEVEL commas only, so a comma inside a nested call or an option
/// object does not tear an argument in half.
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

/// Does a JavaScript delete call carry `recursive: true` / `force: true` in its
/// option object? `fs.rmSync(p)` removes one file; `fs.rmSync(p, {recursive:
/// true})` removes the tree, and those are different shell commands.
fn js_options_are_recursive(args: &[String]) -> bool {
    static RECURSIVE_OPT: Lazy<Regex> =
        Lazy::new(|| Regex::new(r#"(?i)["']?recursive["']?\s*:\s*true"#).unwrap());
    args.iter().skip(1).any(|a| RECURSIVE_OPT.is_match(a))
}

/// The path a delete argument names, when the argument is ONE plain quoted string
/// literal and nothing else.
///
/// REFUSED, because the target would not be knowable from the text:
///   * anything that is not exactly one quoted literal (a variable, a call, a
///     concatenation, a list, a keyword argument);
///   * an INTERPOLATING literal — `$` (Perl/Ruby/JS), `#{` (Ruby), `${` (JS
///     template), a backtick, or an f-string prefix (Python);
///   * a literal containing a backslash escape, which would not survive being
///     rendered back into a shell word;
///   * an empty path.
///
/// ONE UNWRAPPING IS ALLOWED, for Python only: `os.path.expanduser('~')` and
/// `os.path.expandvars(...)`. That is the idiomatic Python way to write `~`, it
/// produces the home-folder accident directly, and it is a pure text transform of
/// a literal. Nothing else is unwrapped.
fn literal_path(arg: &str, lang: Lang) -> Option<String> {
    let arg = arg.trim();
    if arg.is_empty() {
        return None;
    }
    if matches!(lang, Lang::Python) {
        for wrapper in ["os.path.expanduser", "os.path.expandvars", "expanduser", "expandvars"] {
            if let Some(rest) = arg.strip_prefix(wrapper) {
                let rest = rest.trim_start();
                if let Some(inner) = rest.strip_prefix('(') {
                    let inner = inner.strip_suffix(')')?;
                    return literal_path(inner.trim(), lang);
                }
            }
        }
    }
    let bytes = arg.as_bytes();
    // A Python raw-string prefix is a no-op for a path with no escapes.
    let body = if matches!(lang, Lang::Python) && arg.len() > 1 && (bytes[0] == b'r' || bytes[0] == b'R')
    {
        &arg[1..]
    } else {
        arg
    };
    let b = body.as_bytes();
    if b.len() < 2 {
        return None;
    }
    let quote = b[0];
    if quote != b'\'' && quote != b'"' {
        return None;
    }
    if *b.last()? != quote {
        return None;
    }
    let inner = &body[1..body.len() - 1];
    if inner.is_empty() {
        return None;
    }
    // The literal must not CONTAIN the quote character (that would mean the
    // "literal" is really two literals with something between them), and must
    // carry no interpolation or escape.
    if inner.as_bytes().contains(&quote) {
        return None;
    }
    if inner.contains('\\')
        || inner.contains('$')
        || inner.contains('`')
        || inner.contains("#{")
        || inner.contains('\n')
        || inner.contains('\r')
    {
        return None;
    }
    Some(inner.to_string())
}

/// Render one recognised delete as the shell command that means the same thing.
///
/// Single-quoted so a path with a space still lines up with the shell rows (each
/// accepts an optional opening quote before the target). A path carrying a single
/// quote, a double quote, a backslash or a `$` is REFUSED by [`literal_path`]
/// before it reaches here, so the rendering can never produce a second shell word
/// or a substitution.
fn as_shell(d: &InterpreterDelete) -> String {
    if d.recursive {
        format!("rm -rf '{}'", d.path)
    } else {
        format!("rm -f '{}'", d.path)
    }
}

/// Every recognised interpreter delete in `cmd`, rendered as its shell equivalent.
///
/// The list is what the caller feeds to the existing shell predicates. An empty
/// list means "nothing recognised", which is the overwhelming majority of
/// commands and is indistinguishable from today's behaviour.
pub(crate) fn deletes_as_shell(cmd: &str) -> Vec<String> {
    let view = crate::patterns::blank_heredoc_bodies_for_interpreter_scan(cmd);
    let mut out = Vec::new();
    for seg in crate::classifier::command_rules::split_shell_segments(&view) {
        let resolved = crate::patterns::resolve_segment_for_interpreter_scan(&seg);
        // The RAW segment is tried too: `resolve_segment` peels wrappers, and a
        // wrapper it cannot see through leaves the segment unchanged, so trying
        // both costs one extra parse and can only ever find MORE.
        for candidate in [resolved.as_str(), seg.trim()] {
            let Some((lang, program)) = inline_program(candidate) else {
                continue;
            };
            for d in deletes_in_program(&program, lang) {
                let rendered = as_shell(&d);
                if !out.contains(&rendered) {
                    out.push(rendered);
                }
            }
        }
    }
    out
}

