//! Write-vs-execute distinction + in-script delete facts for heredoc SCRIPT WRITES (the GATE-CARD
//! investigation gap).
//!
//! Live failure (OWLKA_CURRENT): a `cat > script.sh << 'EOF' …` WRITE whose heredoc BODY contained `rm
//! -rf /Applications/Owlka.app.pre-0.1.33` and `rm -rf "$STAGE"` was judged by the risky commands
//! INSIDE the script TEXT — the card claimed a deletion was happening ("Permanently delete the folder
//! …") when the command only WRITES a file. Three gaps, all closed here:
//!
//!   1. **Write vs execute.** A heredoc fed to a WRITE SINK (`cat > f <<EOF`,
//!      `tee f <<EOF`) is DATA being saved, not commands being run. The
//!      classifier already treats heredoc bodies as data
//!      (`sanitize_for_pattern_match` blanks them), but the pre-judge's own
//!      fact parsers (`parse_delete_anywhere`, the push/rewind/pipe parsers and
//!      the compound decomposition) split on newlines and so read body lines as
//!      executed segments. [`exec_view`] gives those parsers a body-blanked
//!      view, so the facts describe the WRITE, never a fictional delete.
//!      CRITICAL boundary: a heredoc fed to an INTERPRETER (`bash <<EOF`,
//!      `python3 <<EOF`, or any pipe into one) IS executed — its body is left
//!      intact so today's delete/rewind facts (and routing hints) are not
//!      weakened.
//!   2. **In-script delete facts.** For a write-sink heredoc, the body is
//!      scanned (as text under analysis, never executed) for `rm`-class delete
//!      commands, and every LITERAL target is NAMED in the computed facts —
//!      framed honestly as "if that script is later run, it would delete …".
//!   3. **In-script variable resolution.** `VAR=value` assignments in the same
//!      command/script are traced IN ORDER (shell semantics) and substituted
//!      into delete targets, so `STAGE="/tmp/x"` + `rm -rf "$STAGE"` names
//!      `/tmp/x`. Genuinely-dynamic targets (`$(…)`, `$$`, an unassigned or
//!      reassigned-to-dynamic variable) are counted and stated as
//!      "could not be pinned down" — honest uncertainty, never silence and
//!      never fiction (the J-8 rule).
//!
//! ROUTING IS UNTOUCHED (GATE-1): everything here is FACTS/prose input. The
//! bucket still comes from the classifier (which already saw the heredoc body
//! as data), so what cards vs auto-approves does not change — only what the
//! card SAYS.
//!
//! TARGET NAMING: in-script delete targets are shown as the FULL literal path as written/resolved
//! (CLARITY-1: the displayed card carries the computed concrete targets unredacted — maximum clarity).
//! A token that cannot be read honestly is never echoed.

use std::collections::HashMap;

use once_cell::sync::Lazy;
use regex::Regex;

use super::*;

// ── Bounds (blocking gate hot path) ──────────────────────────────────────────

/// Most body lines scanned per command; a longer script sets
/// [`ScriptWrite::scan_truncated`] and the stakes say so.
const SCRIPT_MAX_BODY_LINES: usize = 500;
/// Most named delete targets carried (the rest are summarised by count).
const SCRIPT_MAX_TARGETS: usize = 6;
/// Most traced variables (a pathological script stops accumulating; lookups
/// past the cap simply stay unresolved — the honest direction).
const SCRIPT_MAX_VARS: usize = 64;

// ── Heredoc discovery ────────────────────────────────────────────────────────

/// A heredoc opener: `<<` (optionally `<<-`), an optional quote, a delimiter
/// WORD. Same shape the classifier's sanitizer recognises (no backreference for
/// the closing quote — capturing the WORD is enough to find the body's end).
static HEREDOC_OPENER_RE: Lazy<Regex> =
    Lazy::new(|| Regex::new(r#"<<-?\s*['"]?([A-Za-z_][A-Za-z0-9_]*)"#).unwrap());

/// Interpreter command words: a heredoc consumed by (or piped into) one of
/// these EXECUTES its body. Matched on the basename of each opener-line token
/// so `/usr/bin/python3 <<EOF` counts. Deliberately broad — when in doubt the
/// body is treated as EXECUTED (today's behaviour, the no-weakening direction).
const INTERPRETERS: &[&str] = &[
    "sh", "bash", "zsh", "dash", "ksh", "fish", "python", "python2", "python3", "ruby", "perl",
    "node", "osascript", "expect", "Rscript",
];

/// One discovered heredoc: its opener line, body text, and whether its consumer
/// is an interpreter (body executed) or a data/write sink (body is data).
#[derive(Debug, Clone)]
pub(crate) struct Heredoc {
    /// The full text of the line carrying the `<<` opener.
    pub(crate) opener_line: String,
    /// The body lines (delimiter line excluded), joined with `\n`.
    pub(crate) body: String,
    /// True when the opener line names an interpreter anywhere (the body runs).
    pub(crate) interpreter_fed: bool,
    /// True when the body scan stopped at [`SCRIPT_MAX_BODY_LINES`].
    pub(crate) truncated: bool,
}

/// True when an opener line's command context would EXECUTE the heredoc body:
/// any token on the line whose basename is an interpreter word. Conservative
/// by design — `ssh host bash <<EOF`, `cat <<EOF | python3` and plain
/// `bash <<EOF` all count.
fn opener_feeds_interpreter(line: &str) -> bool {
    line.split_whitespace().any(|tok| {
        let tok = strip_matching_quotes(tok);
        let base = basename(tok);
        let base = base.trim_start_matches("sudo");
        INTERPRETERS.contains(&base) || INTERPRETERS.contains(&tok)
    })
}

/// Command words that EXECUTE a body handed to them (beyond the bare
/// [`INTERPRETERS`]): the run-a-command wrappers a piped/substituted script
/// body is routed through — `eval`, `xargs`, `source` / `.`. Used ONLY by the
/// output-consumed check below; `opener_feeds_interpreter` stays interpreter-
/// only (a plain `bash <<EOF` distinction).
fn is_executor_word(tok: &str) -> bool {
    let tok = strip_matching_quotes(tok);
    let base = basename(tok);
    let base = base.trim_start_matches("sudo");
    matches!(base, "eval" | "xargs" | "source" | ".")
        || INTERPRETERS.contains(&base)
        || INTERPRETERS.contains(&tok)
}

/// The first REAL command word of a pipe segment, stepping over the
/// run-a-command prefixes (`sudo`, `env`, `command`, `nohup`, `time`) so
/// `| sudo xargs rm` still sees `xargs`.
fn first_command_word(seg: &str) -> Option<&str> {
    let mut it = seg.split_whitespace();
    let mut w = it.next()?;
    while matches!(w, "sudo" | "env" | "command" | "nohup" | "time") {
        w = it.next()?;
    }
    Some(w)
}

/// True when a TOP-LEVEL single-pipe (`|`, not `||`) on the opener line feeds
/// the heredoc's output into an EXECUTOR (`| xargs rm`, `| bash`, `| eval …`).
/// A harmless downstream (`tee f <<EOF | cat`) is NOT consumed — the body is
/// still saved as data. Quote-aware; process substitution handled separately.
fn pipe_downstream_has_executor(line: &str) -> bool {
    let bytes = line.as_bytes();
    let mut segs: Vec<String> = Vec::new();
    let mut cur = String::new();
    let (mut in_single, mut in_double) = (false, false);
    let mut i = 0;
    while i < bytes.len() {
        let c = bytes[i];
        match c {
            b'\\' if !in_single => {
                // PANIC-SAFE ESCAPE. This used to push `bytes[i + 1] as char` — a raw BYTE reinterpreted as a
                // character — and advance `i += 2` unconditionally. When the escaped character is multibyte, `i`
                // landed on a UTF-8 CONTINUATION byte and the `_` arm below then sliced `line[i..i + ch_len]` from a
                // non-boundary and panicked:
                //
                //     cat <<EOF > /tmp/caf\é.txt
                //     -> byte index 22 is not a char boundary, inside 'é'
                //
                // This runs over the agent's PROPOSED SHELL COMMAND — the same chokepoint the `name=✅` crash came
                // through — so an accent in a filename crashed the gate and shipped the user a card nobody had
                // analysed. Copy the whole escaped CHARACTER instead.
                cur.push('\\');
                if let Some(esc) = line[i + 1..].chars().next() {
                    cur.push(esc);
                    i += 1 + esc.len_utf8();
                    continue;
                }
            }
            b'\'' if !in_double => {
                in_single = !in_single;
                cur.push('\'');
            }
            b'"' if !in_single => {
                in_double = !in_double;
                cur.push('"');
            }
            b'|' if !in_single && !in_double => {
                // `||` is logical OR (downstream gets NO stdin) — not a data pipe.
                if i + 1 < bytes.len() && bytes[i + 1] == b'|' {
                    cur.push_str("||");
                    i += 2;
                    continue;
                }
                segs.push(std::mem::take(&mut cur));
            }
            _ => {
                // Boundary-clamped: never slice mid-character, whatever `i` is.
                let end = char_slice_end(line, i, utf8_len(c));
                if end <= i {
                    i += 1; // defensive: always make progress
                    continue;
                }
                cur.push_str(&line[i..end]);
                i = end;
                continue;
            }
        }
        i += 1;
    }
    segs.push(cur);
    // The FIRST segment is the heredoc producer; only DOWNSTREAM segments run
    // its output.
    segs.iter()
        .skip(1)
        .any(|seg| first_command_word(seg).is_some_and(is_executor_word))
}

/// True when the heredoc command is NESTED inside a command/process
/// substitution (`eval "$(cat <<EOF)"`, `$(cat <<EOF)`, `. <(cat <<EOF)`,
/// `` `cat <<EOF` ``) — its output is captured and EXECUTED, so the body is
/// NOT saved data. Depth-tracks `$(` / `<(` / `>(` / backticks up to the `<<`;
/// a substitution that CLOSES before the `<<` (`cat > $(date).sh <<EOF`, where
/// the `$(…)` is only an argument) does NOT count.
fn substitution_open_at_heredoc(line: &str) -> bool {
    let Some(hd) = HEREDOC_OPENER_RE.find(line).map(|m| m.start()) else {
        return false;
    };
    let bytes = line.as_bytes();
    let mut depth = 0i32;
    let mut sub_seen = false;
    let (mut in_single, mut in_double, mut in_back) = (false, false, false);
    let mut i = 0;
    while i < hd {
        match bytes[i] {
            b'\\' if !in_single => {
                i += 2;
                continue;
            }
            b'\'' if !in_double && !in_back => in_single = !in_single,
            b'"' if !in_single && !in_back => in_double = !in_double,
            b'`' if !in_single => {
                in_back = !in_back;
                sub_seen = true;
            }
            b'(' if !in_single => {
                let prev = if i > 0 { bytes[i - 1] } else { b' ' };
                if matches!(prev, b'$' | b'<' | b'>') {
                    sub_seen = true;
                }
                depth += 1;
            }
            b')' if !in_single => depth -= 1,
            _ => {}
        }
        i += 1;
    }
    in_back || (depth > 0 && sub_seen)
}

/// True when the heredoc opener line routes the body's OUTPUT into something that EXECUTES it — a
/// command/process substitution wrapping the producer, or a top-level pipe into an executor. Such a
/// heredoc is NOT a data write even if it also has a `>`/`tee` sink (spec re-review: the reviewer's
/// `eval "$(cat <<EOF)"` / `$(cat <<EOF)` / `. <(cat <<EOF)` / `source <(…)` / `cat <<EOF | xargs rm
/// -rf` shapes were mis-classified as sink-less writes).
fn opener_output_consumed(line: &str) -> bool {
    substitution_open_at_heredoc(line) || pipe_downstream_has_executor(line)
}

/// True when the opener line carries a genuine WRITE SINK (`>`/`>>`/`tee`) —
/// presence detection (empty var map is fine; unresolved `$OUT` still counts
/// as a sink). Used by [`exec_view`] to decide whether a body is saved data.
fn opener_has_write_sink(line: &str) -> bool {
    opener_write_target(line, &VarMap::new()).is_some()
}

/// Find every heredoc in `cmd` (line-based, mirroring the classifier's
/// sanitizer walk so the two can't disagree about where a body starts/ends).
pub(crate) fn find_heredocs(cmd: &str) -> Vec<Heredoc> {
    if !cmd.contains("<<") {
        return Vec::new();
    }
    let mut out: Vec<Heredoc> = Vec::new();
    // (delimiter, dash_strip, index into `out`)
    let mut pending: Vec<(String, bool, usize)> = Vec::new();
    for line in cmd.split_inclusive('\n') {
        if let Some((delim, dash, idx)) = pending.first().cloned() {
            let probe = if dash {
                line.trim_start_matches(['\t', ' ']).trim_end_matches('\n')
            } else {
                line.trim_end_matches('\n')
            };
            if probe == delim {
                pending.remove(0);
            } else {
                let doc = &mut out[idx];
                if doc.body.lines().count() >= SCRIPT_MAX_BODY_LINES {
                    doc.truncated = true;
                } else {
                    doc.body.push_str(line);
                }
            }
            continue;
        }
        // Not in a body: detect openers on this line. A here-STRING (`<<<`) is
        // not a heredoc — the opener regex's `<<-?` would match the first two
        // `<`; guard by checking the match is not followed by another `<`.
        for cap in HEREDOC_OPENER_RE.captures_iter(line) {
            let whole = cap.get(0).unwrap();
            if line[whole.end()..].starts_with('<') || line[..whole.start()].ends_with('<') {
                continue;
            }
            let dash = whole.as_str().starts_with("<<-");
            let delim = cap[1].to_string();
            let idx = out.len();
            out.push(Heredoc {
                opener_line: line.trim_end_matches('\n').to_string(),
                body: String::new(),
                interpreter_fed: opener_feeds_interpreter(line),
                truncated: false,
            });
            pending.push((delim, dash, idx));
        }
    }
    // Trailing newline hygiene on bodies.
    for d in &mut out {
        while d.body.ends_with('\n') {
            d.body.pop();
        }
    }
    out
}

/// The EXECUTED-command view of `cmd`: the body (and closing delimiter line) of
/// every NON-interpreter heredoc blanked to spaces (length- and line-
/// preserving), so the pre-judge's fact parsers and compound decomposition
/// never read saved script TEXT as executed commands. An interpreter-fed
/// heredoc's body is kept VERBATIM (it really runs — no weakening). A command
/// with no heredocs is returned unchanged.
pub(crate) fn exec_view(cmd: &str) -> String {
    if !cmd.contains("<<") {
        return cmd.to_string();
    }
    let mut result = String::with_capacity(cmd.len());
    let mut pending: Vec<(String, bool, bool)> = Vec::new(); // (delim, dash, blank)
    for line in cmd.split_inclusive('\n') {
        if let Some((delim, dash, blank)) = pending.first().cloned() {
            let probe = if dash {
                line.trim_start_matches(['\t', ' ']).trim_end_matches('\n')
            } else {
                line.trim_end_matches('\n')
            };
            let closes = probe == delim;
            if closes {
                pending.remove(0);
            }
            if blank {
                // Body AND the closing delimiter line are heredoc syntax/data,
                // not commands — blank both (the delimiter word would otherwise
                // surface as a bogus one-word "command" segment).
                for ch in line.chars() {
                    result.push(if ch == '\n' { '\n' } else { ' ' });
                }
            } else {
                result.push_str(line);
            }
            continue;
        }
        result.push_str(line);
        for cap in HEREDOC_OPENER_RE.captures_iter(line) {
            let whole = cap.get(0).unwrap();
            if line[whole.end()..].starts_with('<') || line[..whole.start()].ends_with('<') {
                continue;
            }
            let dash = whole.as_str().starts_with("<<-");
            // Blank ONLY a genuine data write: a heredoc with a write sink whose body is NOT executed — not fed
            // to an interpreter, and its output not captured/piped into an executor (spec re-review). A sink-less
            // or output-consumed heredoc keeps its body verbatim so the delete facts re-appear (main's correct
            // behaviour).
            let blank = opener_has_write_sink(line)
                && !opener_feeds_interpreter(line)
                && !opener_output_consumed(line);
            pending.push((cap[1].to_string(), dash, blank));
        }
    }
    result
}

// ── In-script variable tracing + expansion (fix 3) ───────────────────────────

/// A traced shell variable: `Some(literal)` when its value is a resolved
/// literal; `None` when the variable is KNOWN but unresolvable (assigned from a
/// substitution / another unknown) — a poisoned entry blocks a stale earlier
/// literal from mis-resolving later uses.
pub(crate) type VarMap = HashMap<String, Option<String>>;

static ASSIGNMENT_RE: Lazy<Regex> =
    Lazy::new(|| Regex::new(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)=(.*)$").unwrap());

/// If `seg` is a plain `VAR=value` / `export VAR=value` assignment statement,
/// fold it into `vars` (shell-ordered: the caller feeds segments in execution
/// order). A value that does not resolve to a clean literal POISONS the entry
/// (`None`) so an earlier literal can never mis-resolve a later use. Returns
/// true when the segment was an assignment (the caller then skips other parses).
pub(crate) fn fold_assignment(seg: &str, vars: &mut VarMap) -> bool {
    let Some(cap) = ASSIGNMENT_RE.captures(seg) else {
        return false;
    };
    let name = cap[1].to_string();
    let raw_value = cap[2].trim();
    // `VAR=v some-command` is an env-prefixed COMMAND, not a standalone
    // assignment statement — the value token must be the whole remainder
    // (quoted values may contain spaces; an unquoted value with a space means
    // a trailing command word).
    let expanded = expand_vars(raw_value, vars);
    let stripped = strip_matching_quotes(&expanded).to_string();
    let is_quoted_whole = expanded.len() != stripped.len();
    if vars.len() >= SCRIPT_MAX_VARS && !vars.contains_key(&name) {
        return !(!is_quoted_whole && stripped.contains(char::is_whitespace));
    }
    if !is_quoted_whole && stripped.contains(char::is_whitespace) {
        // Either an env-prefixed COMMAND (`VAR=v cmd …`) or an assignment with
        // a complex multi-word value (`VAR=$(cmd arg)`). We cannot tell which
        // without a real shell parse, so do BOTH safe things: POISON the var
        // (a stale earlier literal must never mis-resolve a later use) and
        // return false so the caller still parses the segment as a possible
        // command (the env-prefix case folds its own head assignments).
        vars.insert(name, None);
        return false;
    }
    let clean = !stripped.is_empty()
        && !stripped.contains(|c: char| {
            c.is_control() || matches!(c, '`' | '*' | '?' | '[' | '"' | '\'' | '\\')
        })
        && !stripped.contains("$(")
        // A `$` is only tolerable as a resolvable home prefix the delete
        // resolver understands (`$HOME/…`).
        && (!stripped.contains('$')
            || stripped.starts_with("$HOME/")
            || stripped == "$HOME"
            || stripped.starts_with("${HOME}/")
            || stripped == "${HOME}");
    vars.insert(name, if clean { Some(stripped) } else { None });
    true
}

/// Expand `$VAR` / `${VAR}` references in `token` from `vars`, QUOTE-AWARE the
/// way a shell is: no expansion inside single quotes; expansion inside double
/// quotes and bare text; a backslash-escaped `\$` stays literal. A reference to
/// an unknown or poisoned variable is left VERBATIM (the downstream suspect
/// path then states the uncertainty — never a guess).
pub(crate) fn expand_vars(token: &str, vars: &VarMap) -> String {
    if !token.contains('$') || vars.is_empty() {
        return token.to_string();
    }
    let bytes = token.as_bytes();
    let mut out = String::with_capacity(token.len());
    let mut in_single = false;
    let mut in_double = false;
    let mut i = 0;
    while i < bytes.len() {
        let c = bytes[i];
        match c {
            b'\\' if !in_single && i + 1 < bytes.len() => {
                // SECOND COPY of the escape defect fixed in `pipe_downstream_has_executor`. Pushing `bytes[i + 1] as
                // char` and advancing 2 lands `i` on a UTF-8 continuation byte whenever the escaped character is
                // multibyte, and the plain-byte arm below then sliced from a non-boundary. Fixing only the first copy
                // left this one live — the new totality test caught it immediately, which is the argument for the
                // test over another careful read.
                out.push('\\');
                if let Some(esc) = token[i + 1..].chars().next() {
                    out.push(esc);
                    i += 1 + esc.len_utf8();
                    continue;
                }
                i += 1;
                continue;
            }
            b'\'' if !in_double => {
                in_single = !in_single;
                out.push('\'');
                i += 1;
                continue;
            }
            b'"' if !in_single => {
                in_double = !in_double;
                out.push('"');
                i += 1;
                continue;
            }
            b'$' if !in_single => {
                // `${NAME}` or `$NAME`.
                let rest = &token[i + 1..];
                let (name, consumed) = if let Some(inner) = rest.strip_prefix('{') {
                    match inner.find('}') {
                        Some(end) => (&inner[..end], end + 3),
                        None => ("", 0),
                    }
                } else {
                    let end = rest
                        .find(|ch: char| !(ch.is_ascii_alphanumeric() || ch == '_'))
                        .unwrap_or(rest.len());
                    (&rest[..end], end + 1)
                };
                let is_ident = !name.is_empty()
                    && !name.starts_with(|ch: char| ch.is_ascii_digit())
                    && name.chars().all(|ch| ch.is_ascii_alphanumeric() || ch == '_');
                if is_ident {
                    if let Some(Some(v)) = vars.get(name) {
                        out.push_str(v);
                        i += consumed;
                        continue;
                    }
                }
                out.push('$');
                i += 1;
                continue;
            }
            _ => {}
        }
        // Plain byte: copy the full UTF-8 char, boundary-clamped (— the same defect as the escape arm above;
        // `A=1; B=\é$A; cat <<EOF …` reached here with `i` mid-character and panicked).
        let end = char_slice_end(token, i, utf8_len(bytes[i]));
        if end <= i {
            i += 1; // defensive: always make progress
            continue;
        }
        out.push_str(&token[i..end]);
        i = end;
    }
    out
}

/// Byte length of the UTF-8 character starting with `first`.
///
/// DEFENCE IN DEPTH: the `_ => 2` fallthrough used to claim a CONTINUATION byte (0x80–0xBF) was a
/// 2-byte lead, which is how a mid-character index turned into a slice that panicked. Continuation
/// bytes now report 1, so even if some future caller loses alignment the walk re-syncs instead of
/// crashing. Callers must STILL clamp to a real boundary (see `char_slice_end`) — this is the second
/// belt, not the first.
fn utf8_len(first: u8) -> usize {
    match first {
        b if b < 0x80 => 1,
        b if (0x80..0xC0).contains(&b) => 1, // continuation byte: never a lead
        b if b >= 0xF0 => 4,
        b if b >= 0xE0 => 3,
        _ => 2,
    }
}

/// The largest `end <= start + want` that is a real char boundary of `s`.
/// Guarantees `&s[start..char_slice_end(s, start, want)]` cannot panic.
fn char_slice_end(s: &str, start: usize, want: usize) -> usize {
    let mut end = (start + want).min(s.len());
    while end > start && !s.is_char_boundary(end) {
        end -= 1;
    }
    end
}

// ── Script-write facts (fixes 1 + 2) ─────────────────────────────────────────

/// One in-script delete target NAMED from the saved script text.
#[derive(Debug, Clone)]
pub(crate) struct ScriptDeleteTarget {
    /// The full literal target as written/resolved (CLARITY-1: unredacted).
    pub(crate) display: String,
    /// `rm -r`-class (a folder and everything inside it) vs a plain file rm.
    pub(crate) recursive: bool,
    /// The variable name this target was resolved FROM (`STAGE` for
    /// `rm -rf "$STAGE"`), so the stakes can say where the value came from.
    pub(crate) via_var: Option<String>,
}

/// The computed facts of a WRITE-SINK heredoc command: what file is being
/// written, and what the saved text would delete IF LATER RUN.
#[derive(Debug, Clone)]
pub(crate) struct ScriptWrite {
    /// Card-safe basename of the file being written (`ship.sh`).
    pub(crate) script_name: Option<String>,
    /// Full literal path of the file being written, when card-safe.
    pub(crate) script_display: Option<String>,
    /// True for `>>` (append) — the write does not replace an existing file.
    pub(crate) append: bool,
    /// Every NAMED delete target found in the script text (capped).
    pub(crate) delete_targets: Vec<ScriptDeleteTarget>,
    /// Delete commands whose target could NOT be read honestly (dynamic /
    /// unresolvable) — stated as uncertainty, never silence.
    pub(crate) unconfirmed_deletes: usize,
    /// Named targets beyond the display cap.
    pub(crate) extra_targets: usize,
    /// The body scan stopped early (a very long script) — stated plainly.
    pub(crate) scan_truncated: bool,
    /// The written script is ALSO invoked later in the SAME command
    /// (`cat > /tmp/x.sh <<EOF … EOF; bash /tmp/x.sh`) — so "nothing runs yet"
    /// would be false. The prose then says it writes AND runs it here.
    pub(crate) written_then_run: bool,
}

/// Whether a display string is safe to interpolate into quoted card prose.
/// Unlike the basename guard in `git_delete`, a full path here may contain `/`
/// and spaces — only quote/backslash/control characters are rejected.
fn is_card_safe_display(s: &str) -> bool {
    !s.is_empty()
        && !s.contains(|c: char| {
            c.is_control() || matches!(c, '"' | '\'' | '`' | '\\')
        })
}

/// The stdout-redirect (or `tee`) FILE target of an opener line, raw token.
/// `None` when the line writes nowhere we can name (no redirect, `/dev/null`,
/// an fd-dup like `2>&1`, or an unreadable token).
fn opener_write_target(line: &str, vars: &VarMap) -> Option<(String, bool)> {
    let bytes = line.as_bytes();
    let mut in_single = false;
    let mut in_double = false;
    let mut i = 0;
    // Every redirect target on the line, in order — the FIRST real file (not
    // `/dev/null`, not an fd-dup) is the write target; `cat > x.sh 2>/dev/null`
    // must name `x.sh`, never the null sink.
    let mut candidates: Vec<(usize, bool)> = Vec::new(); // (target start, append)
    while i < bytes.len() {
        match bytes[i] {
            b'\\' if !in_single => i += 1,
            b'\'' if !in_double => in_single = !in_single,
            b'"' if !in_single => in_double = !in_double,
            b'>' if !in_single && !in_double => {
                // `<<` handled elsewhere; here `>` or `>>`. Skip fd-dup `>&`.
                let append = i + 1 < bytes.len() && bytes[i + 1] == b'>';
                let after = i + if append { 2 } else { 1 };
                if after < bytes.len() && bytes[after] == b'&' {
                    i = after; // `>&2` fd-dup — not a file write
                } else {
                    let rest = line[after..].trim_start();
                    let start = line.len() - rest.len();
                    candidates.push((start, append));
                    i = after.saturating_sub(1);
                }
            }
            _ => {}
        }
        i += 1;
    }
    let real_file = candidates.into_iter().find(|(start, _)| {
        line[*start..].split_whitespace().next().is_some_and(|t| {
            let t = strip_matching_quotes(t);
            !t.is_empty() && t != "/dev/null"
        })
    });
    let (start, append) = match real_file {
        Some(f) => f,
        None => {
            // `… | tee [-a] <path>` also writes the body to a file.
            static TEE_RE: Lazy<Regex> =
                Lazy::new(|| Regex::new(r"(?:^|\|)\s*tee\s+(-a\s+)?(\S+)").unwrap());
            let cap = TEE_RE.captures(line)?;
            let raw = cap.get(2).unwrap().as_str().to_string();
            let append = cap.get(1).is_some();
            let expanded = expand_vars(&raw, vars);
            let stripped = strip_matching_quotes(&expanded).to_string();
            return Some((stripped, append));
        }
    };
    let raw: String = line[start..]
        .split_whitespace()
        .next()
        .unwrap_or("")
        .to_string();
    let expanded = expand_vars(&raw, vars);
    let stripped = strip_matching_quotes(&expanded).to_string();
    if stripped.is_empty() || stripped == "/dev/null" {
        return None;
    }
    Some((stripped, append))
}

/// Parse the SCRIPT-WRITE facts out of `cmd`: `Some` iff the command carries at
/// least one WRITE-SINK heredoc (a heredoc whose consumer saves the body rather
/// than executing it). The FIRST write-sink heredoc provides the facts. Facts
/// only — never a route (GATE-1).
pub(crate) fn parse_script_write(cmd: &str) -> Option<ScriptWrite> {
    let docs = find_heredocs(cmd);
    // A genuine data-write heredoc: NOT interpreter-fed and its output NOT captured/piped into an
    // executor (spec re-review — the `eval "$(cat <<EOF)"` / `$(cat <<EOF)` / `. <(cat <<EOF)` / `source
    // <(…)` shapes must NOT be minted as a phantom "write"; they route to the body's real delete facts
    // instead).
    let doc = docs
        .iter()
        .find(|d| !d.interpreter_fed && !opener_output_consumed(&d.opener_line))?;

    // Variables assigned BEFORE the heredoc (top-level, execution order) seed
    // the map; the body's own assignments then fold in, in order.
    let mut vars: VarMap = VarMap::new();
    if let Some(opener_pos) = cmd.find(&doc.opener_line) {
        for seg in split_top_level_segments(&cmd[..opener_pos]) {
            fold_assignment(&seg, &mut vars);
        }
    }

    // FIX 1 (spec re-review): NO write sink (`>`/`>>`/`tee`) means this is NOT a write — return None so
    // nothing mints an unnamed "Write a file" classification. The `cat <<EOF | xargs rm` / bare-`$(cat
    // <<EOF)` shapes land here (no sink at all).
    let (target, append) = opener_write_target(&doc.opener_line, &vars)?;
    let name = basename(target.trim_end_matches('/'));
    let display_ok = is_card_safe_display(&target)
        && !target.contains('$')
        && !target.contains(|c| matches!(c, '*' | '?' | '['));
    let name_ok = display_ok && !name.is_empty();
    let script_display = display_ok.then(|| target.clone());
    let script_name = name_ok.then_some(name);

    // Scan the body for delete commands (text under analysis, never executed),
    // folding assignments in shell order as we go.
    let mut targets: Vec<ScriptDeleteTarget> = Vec::new();
    let mut unconfirmed = 0usize;
    let mut extra = 0usize;
    for seg in split_top_level_segments(&doc.body) {
        if fold_assignment(&seg, &mut vars) {
            continue;
        }
        // Parse WITHOUT expansion so the ORIGINAL `$VAR` reference stays
        // visible for honest labelling; expansion is applied per token below.
        let Some(d) = parse_delete(&seg) else {
            continue;
        };
        let recursive = matches!(d.kind, DeleteKind::Recursive);
        for tok in &d.raw_targets {
            // Which variable (if any) the token resolves through, for honest
            // "(from the script's own STAGE= setting)" prose.
            let via_var = first_var_reference(tok)
                .filter(|name| matches!(vars.get(name.as_str()), Some(Some(_))));
            let expanded = expand_vars(tok, &vars);
            let stripped = strip_matching_quotes(&expanded).to_string();
            let dynamic = stripped.contains('$')
                || stripped.contains('`')
                || stripped.contains(|c: char| matches!(c, '*' | '?' | '['))
                || !is_card_safe_display(&stripped);
            if dynamic {
                unconfirmed += 1;
                continue;
            }
            if targets.len() >= SCRIPT_MAX_TARGETS {
                extra += 1;
                continue;
            }
            targets.push(ScriptDeleteTarget {
                display: stripped,
                recursive,
                via_var,
            });
        }
    }

    // FIX 4 (spec re-review, the NIT): the written script is ALSO invoked later in the SAME command —
    // "nothing runs yet" would be false.
    let written_then_run = script_display
        .as_deref()
        .is_some_and(|disp| script_invoked_after_write(cmd, &doc.opener_line, disp));

    Some(ScriptWrite {
        script_name,
        script_display,
        append,
        delete_targets: targets,
        unconfirmed_deletes: unconfirmed,
        extra_targets: extra,
        scan_truncated: doc.truncated,
        written_then_run,
    })
}

/// True when `script_display` (a just-written file) is EXECUTED in a later
/// top-level segment of the same command (`… EOF; bash /tmp/x.sh`, `… ; ./x.sh`,
/// `… ; sh x.sh`). It counts ONLY as a RUN: the script is the command word
/// itself, or the argument of an interpreter/executor (`bash`/`sh`/`source`/…).
/// A mere REFERENCE (`chmod +x x.sh`, `ls x.sh`, `mv x.sh y`) does NOT count.
/// Scans the body-blanked exec view so a reference inside the saved script text
/// never counts, and skips the write segment itself.
fn script_invoked_after_write(cmd: &str, opener_line: &str, script_display: &str) -> bool {
    let exec = exec_view(cmd);
    let base = basename(script_display.trim_end_matches('/'));
    let target_ref = format!("./{base}");
    let is_the_script = |t: &str| {
        t == script_display
            || t == target_ref
            || (t.contains('/') && basename(t.trim_end_matches('/')) == base)
    };
    let segs = split_top_level_segments(&exec);
    let Some(idx) = segs.iter().position(|s| s.contains(opener_line)) else {
        return false;
    };
    segs.iter().skip(idx + 1).any(|seg| {
        let mut toks = seg.split_whitespace().map(strip_matching_quotes);
        // The command word (stepping over sudo/env/… wrappers).
        let mut cmd_word = match toks.next() {
            Some(w) => w,
            None => return false,
        };
        while matches!(cmd_word, "sudo" | "env" | "command" | "nohup" | "time") {
            cmd_word = match toks.next() {
                Some(w) => w,
                None => return false,
            };
        }
        // Direct exec: the script IS the command (`/tmp/x.sh`, `./x.sh`).
        if is_the_script(cmd_word) {
            return true;
        }
        // Interpreter/executor running the script as an argument.
        if is_executor_word(cmd_word) {
            return toks.any(|t| is_the_script(t));
        }
        false
    })
}

/// The FIRST `$VAR` / `${VAR}` identifier referenced in a token (quote-state
/// ignored — this only labels the prose; expansion itself is quote-aware).
fn first_var_reference(tok: &str) -> Option<String> {
    static VAR_REF_RE: Lazy<Regex> =
        Lazy::new(|| Regex::new(r"\$\{?([A-Za-z_][A-Za-z0-9_]*)\}?").unwrap());
    VAR_REF_RE.captures(tok).map(|c| c[1].to_string())
}

// ── Prose ────────────────────────────────────────────────────────────────────

/// The plain-English resolved ACTION for a script write: a WRITE, never a delete — the distinction
/// ("the action is Write, not the delete").
pub(crate) fn script_write_resolved_action(sw: &ScriptWrite) -> String {
    let risky = !sw.delete_targets.is_empty() || sw.unconfirmed_deletes > 0;
    // FIX 4: written AND run in the same command — the deletes DO happen here.
    if sw.written_then_run && risky {
        return match &sw.script_name {
            Some(name) => format!("Write the script file \"{name}\" and run it (it deletes files)"),
            None => "Write a script file and run it (it deletes files)".to_string(),
        };
    }
    match (&sw.script_name, risky) {
        (Some(name), true) => {
            format!("Write the script file \"{name}\" (it contains delete steps but nothing runs yet)")
        }
        (Some(name), false) if sw.written_then_run => {
            format!("Write the file \"{name}\" and run it on this computer")
        }
        (Some(name), false) => format!("Write the file \"{name}\" on this computer"),
        (None, true) => {
            "Write a script file (it contains delete steps but nothing runs yet)".to_string()
        }
        (None, false) => "Write a file on this computer".to_string(),
    }
}

/// The concrete-stakes line for a script write: says plainly that this step
/// only WRITES the file, then NAMES every literal delete target the saved text
/// would remove IF LATER RUN (fix 2), with resolved variables labelled (fix 3)
/// and honest uncertainty for anything dynamic.
pub(crate) fn script_write_stakes_line(sw: &ScriptWrite) -> String {
    // FIX 4: when the same command WRITES then RUNS the script, the deletes are
    // not a "later, separate" step — they happen here. The lead + the target
    // framing + the tail all switch to the runs-now wording.
    let runs = sw.written_then_run;
    let replace = if sw.append {
        ""
    } else {
        " It replaces any existing file with that name."
    };
    let mut line = match (&sw.script_display, runs) {
        (Some(path), false) => format!(
            "This command WRITES the file \"{path}\" — nothing is deleted or run by this step itself.{replace}"
        ),
        (Some(path), true) => format!(
            "This command writes the file \"{path}\" and then runs it in the same step.{replace}"
        ),
        (None, false) => {
            "This command WRITES a file — nothing is deleted or run by this step itself.".to_string()
        }
        (None, true) => {
            "This command writes a script file and then runs it in the same step.".to_string()
        }
    };
    if !sw.delete_targets.is_empty() {
        let named: Vec<String> = sw
            .delete_targets
            .iter()
            .map(|t| {
                let noun = if t.recursive {
                    "the folder"
                } else {
                    "the file"
                };
                match &t.via_var {
                    Some(var) => format!(
                        "{noun} \"{}\" (from the script's own {var}= setting)",
                        t.display
                    ),
                    None => format!("{noun} \"{}\"", t.display),
                }
            })
            .collect();
        let lead = if runs {
            " Because this command also runs it, it would permanently delete"
        } else {
            " If the script it writes is later run, it would permanently delete"
        };
        line.push_str(&format!("{lead} {}", named.join(" and ")));
        if sw.extra_targets > 0 {
            line.push_str(&format!(" and {n} more target(s)", n = sw.extra_targets));
        }
        line.push_str(". A delete like that bypasses the Trash.");
    }
    if sw.unconfirmed_deletes > 0 {
        let n = sw.unconfirmed_deletes;
        line.push_str(&format!(
            " {n} further delete target(s) in the script could not be pinned down from the text (they are only decided when the script runs)."
        ));
    }
    if sw.scan_truncated {
        line.push_str(
            " The script is long, so only its first part could be checked.",
        );
    }
    if !runs && (!sw.delete_targets.is_empty() || sw.unconfirmed_deletes > 0) {
        line.push_str(" Running the script would be a separate step, judged on its own.");
    }
    line
}
