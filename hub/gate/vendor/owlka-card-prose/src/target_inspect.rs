//! Deterministic, read-only TARGET INSPECTION — the investigator's grounding + safety cross-check
//! layer (round-3 deepening, the user's round-2 grading).
//!
//! WHAT THIS CLOSES
//! ----------------
//! Those are FILESYSTEM facts. The card WRITER prompt alone can't GUARANTEE them — an LLM may or may
//! not `ls` the target — so this module gathers them DETERMINISTICALLY and hands them to both the
//! investigator prompt and the deterministic floor. Even a floored delete card then names the target's
//! PROVENANCE (when it was last changed), whether it looks REBUILDABLE (a cache/build output your
//! tools recreate), and whether a NEWER sibling SUPERSEDES it ("these are old copies of X, superseded
//! by the current Y next to them").
//!
//! COMPLEMENTS THE PRE-JUDGE, DOES NOT DUPLICATE IT. The pre-judge already computes the delete COUNTS
//! (file count, in-git-or-not, reversibility) onto `concrete_stakes`. This module adds the THREE
//! things that count does not: age / provenance, supersession, and the rebuildable class — exactly the
//! gaps the user named.
//!
//! THE VERIFY HALF (coordinator amendment). The acting agent's claim — "safe to delete, it's an old
//! copy" — must be CHECKED against the real target, not taken at face value. These deterministic facts
//! ARE that check: the investigator prompt is told to cross-check the agent's stated reason against
//! them.
//!
//! SAFETY (hard design constraint). std::fs READ-ONLY only — `symlink_metadata`,
//! `metadata`, `read_dir`. NO subprocess, NO mutation, NO write, symlinks are never
//! followed into. Bounded: the directory walk caps entries AND depth so a huge tree
//! can never stall the card path (it runs on the background upgrade seam, but must
//! still be fast + panic-free). Sensitive roots (`/`, a bare `$HOME`, `/System`,
//! `/Library`, `/Volumes`, `/usr`, `/etc`) are REFUSED — a card must never stat-walk
//! them. Never executes the command being judged.

use std::path::{Path, PathBuf};
use std::time::SystemTime;

/// Max directory entries walked when sizing/counting a target (bounded so a huge
/// tree can never stall the card). Over the cap → facts report "at least N".
const MAX_WALK_ENTRIES: usize = 4000;

/// Max recursion depth when sizing a directory (a cache tree is shallow-ish; we
/// only need "roughly how big / how many", not an exact deep count).
const MAX_WALK_DEPTH: usize = 3;

/// What KIND of throwaway a rebuildable target is, so the card can say WHY it is
/// safe in the owner's terms ("your tools recreate it automatically").
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum RebuildKind {
    /// `__pycache__` / `*.pyc` — compiled Python, recreated on next run.
    PythonCache,
    /// Xcode `DerivedData` — recreated on the next build.
    XcodeDerived,
    /// A build-output folder (`build`, `target`, `dist`, `out`) — recreated on build.
    BuildOutput,
    /// `node_modules` — reinstalled from the lockfile.
    NodeModules,
    /// A generic cache folder (`.cache`, `Caches`).
    Cache,
}

impl RebuildKind {
    /// A plain-English clause naming WHAT it is and WHY losing it costs nothing.
    fn clause(self) -> &'static str {
        match self {
            RebuildKind::PythonCache => "an auto-generated Python cache (a compiled copy of code your \
                tools recreate automatically the next time they run)",
            RebuildKind::XcodeDerived => "Xcode's build cache, which Xcode rebuilds automatically the \
                next time it compiles (only the next build takes a little longer)",
            RebuildKind::BuildOutput => "build output your tools regenerate automatically the next time \
                they build (no original work lives here)",
            RebuildKind::NodeModules => "downloaded third-party code your tools reinstall automatically \
                from the project's lockfile",
            RebuildKind::Cache => "a cache folder your tools rebuild automatically when needed",
        }
    }
}

/// How old a target is, in owner-readable buckets (from its last-changed time).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum AgeBucket {
    /// Last changed within the last ~10 minutes — almost certainly this session.
    ThisSession,
    Today,
    Yesterday,
    /// Roughly N days ago (2..=30).
    DaysAgo(u32),
    /// Older than a month.
    Weeks,
}

impl AgeBucket {
    fn clause(self) -> String {
        match self {
            AgeBucket::ThisSession => "last changed just now, in this session".to_string(),
            AgeBucket::Today => "last changed earlier today".to_string(),
            AgeBucket::Yesterday => "last changed yesterday".to_string(),
            AgeBucket::DaysAgo(n) => format!("last changed about {n} days ago"),
            AgeBucket::Weeks => "last changed more than a month ago".to_string(),
        }
    }
}

/// The kind of the resolved target on disk.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum TargetKind {
    File,
    Dir,
    /// The path could not be found (already gone, or the resolved path is wrong).
    Missing,
    /// A symlink — reported but never followed.
    Symlink,
}

/// The deterministic, read-only facts gathered about ONE delete/modify target.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct TargetFacts {
    /// Card-safe display basename (never a raw path; matches the pre-judge rules).
    pub display_name: String,
    pub kind: TargetKind,
    /// For a directory: number of entries counted (capped; see `count_capped`).
    pub entry_count: Option<usize>,
    /// True when the walk hit the cap, so `entry_count`/`total_bytes` are a floor.
    pub count_capped: bool,
    pub total_bytes: Option<u64>,
    pub age: Option<AgeBucket>,
    pub rebuildable: Option<RebuildKind>,
    /// The basename of a NEWER sibling that supersedes this one (e.g. this is
    /// `Owlka.app.pre-0.1.41` and `Owlka.app` sits next to it, changed more
    /// recently). `None` when no superseding sibling is found.
    pub superseded_by: Option<String>,
}

impl TargetFacts {
    /// A plain-English sentence a non-technical owner can read, answering "what is
    /// it / when from / why safe (or why to be careful)". Never jargon.
    pub fn to_plain_sentence(&self) -> String {
        let name = format!("\u{201c}{}\u{201d}", self.display_name);
        if self.kind == TargetKind::Missing {
            return format!(
                "I looked for {name} on disk but could not find it — it may already be gone, \
                 so this delete would remove nothing."
            );
        }
        // Lead with WHAT it is + size/age.
        let what = match self.kind {
            TargetKind::Dir => {
                let size = self.size_clause();
                match (self.entry_count, size) {
                    (Some(n), Some(sz)) if self.count_capped => {
                        format!("{name} is a folder holding at least {n} files ({sz})")
                    }
                    (Some(n), Some(sz)) => format!("{name} is a folder with {n} files ({sz})"),
                    (Some(n), None) if self.count_capped => {
                        format!("{name} is a folder holding at least {n} files")
                    }
                    (Some(n), None) => format!("{name} is a folder with {n} files"),
                    _ => format!("{name} is a folder"),
                }
            }
            TargetKind::File => match self.size_clause() {
                Some(sz) => format!("{name} is a single file ({sz})"),
                None => format!("{name} is a single file"),
            },
            TargetKind::Symlink => format!("{name} is a shortcut (symlink), not the real folder"),
            TargetKind::Missing => unreachable!(),
        };
        let mut parts: Vec<String> = vec![what];
        if let Some(age) = self.age {
            parts.push(age.clause());
        }
        let mut sentence = parts.join(", ");
        // WHY it is safe — the specific reasons the user asked for.
        if let Some(sup) = &self.superseded_by {
            sentence.push_str(&format!(
                ". It is an OLD copy — the current \u{201c}{sup}\u{201d} sits next to it and was \
                 changed more recently, so removing this older copy loses nothing you still use"
            ));
        } else if let Some(rk) = self.rebuildable {
            sentence.push_str(&format!(". It is {}", rk.clause()));
        }
        format!("{}.", sentence.trim_end_matches('.'))
    }

    fn size_clause(&self) -> Option<String> {
        self.total_bytes.map(human_bytes)
    }
}

/// The full inspection result for a command's target(s).
#[derive(Debug, Clone, PartialEq, Eq, Default)]
pub struct TargetInspection {
    pub targets: Vec<TargetFacts>,
}

impl TargetInspection {
    pub fn is_empty(&self) -> bool {
        self.targets.is_empty()
    }

    /// One plain-English block naming every inspected target — ready to append to
    /// the computed stakes / embed in the prompt. Empty when nothing was inspected.
    pub fn summary(&self) -> String {
        self.targets
            .iter()
            .map(TargetFacts::to_plain_sentence)
            .collect::<Vec<_>>()
            .join(" ")
    }
}

/// Sentence signatures a COMPLETED inspection emits (the stable phrasings of
/// [`TargetFacts::to_plain_sentence`]). Distinctive by construction: each is
/// anchored on this module's own wording (the closing curly quote before the
/// kind, the "on disk but could not find it" probe phrasing), so a pre-judge
/// stakes sentence can never false-match.
const INSPECTION_SIGNATURES: &[&str] = &[
    "on disk but could not find it",
    "\u{201d} is a folder",
    "\u{201d} is a single file",
    "\u{201d} is a shortcut (symlink)",
];

/// True when a facts string carries a COMPLETED deterministic target inspection — i.e. the material
/// "what is the target / is it even there" question was RESOLVED before any writer ran (round-2 #3).
/// The labeled floor uses this to switch its label from the incomplete-plea ("I wasn't able to finish
/// looking into this one…") to an honest "here's what I could establish" — a floor that states a
/// finished inspection must not simultaneously plead blind. Pure + testable.
pub fn summary_establishes_target_state(facts: &str) -> bool {
    INSPECTION_SIGNATURES.iter().any(|sig| facts.contains(sig))
}

/// The display names this inspection summary PROVED ABSENT on disk (the
/// "I looked for “X” on disk but could not find it" sentences). Used by the
/// stakes fold to de-duplicate: when the probe proved the target missing, the
/// pre-judge's speculative "does not currently exist at the expected location"
/// phrasing of the SAME fact must not ship alongside it (round-2 #3 stated the
/// not-found fact twice, in two phrasings). Pure + testable.
pub fn missing_target_names(summary: &str) -> Vec<String> {
    let mut out = Vec::new();
    let mut rest = summary;
    while let Some(start) = rest.find("I looked for \u{201c}") {
        let after = &rest[start + "I looked for \u{201c}".len()..];
        let Some(end) = after.find('\u{201d}') else { break };
        let name = &after[..end];
        let tail = &after[end..];
        if tail.starts_with("\u{201d} on disk but could not find it") && !name.is_empty() {
            out.push(name.to_string());
        }
        rest = &after[end..];
    }
    out
}

/// Inspect the concrete delete target(s) of `command`, resolved against `cwd`.
/// Returns `None` when the command is not a delete we can ground, or no target
/// resolves to a card-safe, inspectable path. READ-ONLY + bounded + panic-free.
///
/// Only the `rm`/`rmdir` delete class is inspected (failing cards were all deletes) — a glob / `$VAR`
/// / substitution target is skipped (never guessed).
pub fn inspect_for_command(command: &str, cwd: &Path) -> Option<TargetInspection> {
    let targets = delete_targets(command);
    if targets.is_empty() {
        return None;
    }
    let mut out = TargetInspection::default();
    for (display_name, raw_token) in targets {
        let Some(abs) = resolve_abs_with_cwd(&raw_token, cwd) else { continue };
        if is_sensitive_root(&abs) {
            continue; // never stat-walk a system root.
        }
        out.targets.push(inspect_path(&display_name, &abs));
        if out.targets.len() >= 5 {
            break; // a card names a few targets, not hundreds.
        }
    }
    if out.targets.is_empty() {
        None
    } else {
        Some(out)
    }
}

/// The ABSOLUTE paths a delete-shaped command actually operates on.
///
/// Same extraction and the same sensitive-root refusal as [`inspect_for_command`], exposed so
/// [`crate::figures`] can measure the action's own set against the set it sits inside ("5GB is if you
/// delete everything - you aren't proposing doing that"). Uncapped, because the count is the point;
/// the caller bounds what it then walks.
pub fn delete_target_paths(command: &str, cwd: &Path) -> Vec<PathBuf> {
    delete_targets(command)
        .into_iter()
        .filter_map(|(_, tok)| resolve_abs_with_cwd(&tok, cwd))
        .filter(|abs| !is_sensitive_root(abs))
        .collect()
}

/// Extract `(display_basename, raw_operand_token)` for each `rm`/`rmdir` operand
/// that has a card-safe basename. The raw token is resolved to an absolute path by
/// the caller (which holds the `cwd`). A glob/var/quote operand is skipped (no
/// safe basename). Mirrors the card-safe basename rules used by
/// [`crate::prose::command_shaped_action`] so naming is consistent.
fn delete_targets(command: &str) -> Vec<(String, String)> {
    // Only inspect a SIMPLE single command — a compound pipeline (`&&`, `|`, `;`,
    // subshell, redirection) is never dissected here (we would risk mis-attributing
    // a target). The pre-judge/command-shaped path handles naming; this is the
    // read-only fact enricher, and for a compound command we simply add nothing.
    if command.contains("&&")
        || command.contains("||")
        || command.contains(';')
        || command.contains('|')
        || command.contains('\n')
        || command.contains("$(")
        || command.contains('`')
        || command.contains('>')
    {
        return Vec::new();
    }
    let toks: Vec<&str> = command.split_whitespace().collect();
    let mut i = 0;
    while let Some(&w) = toks.get(i) {
        if matches!(w, "sudo" | "command" | "env" | "nice" | "nohup" | "time") {
            i += 1;
            continue;
        }
        let is_env_assign = !w.starts_with('-')
            && w.contains('=')
            && w
                .split('=')
                .next()
                .map(|k| !k.is_empty() && k.chars().all(|c| c.is_ascii_alphanumeric() || c == '_'))
                .unwrap_or(false);
        if is_env_assign {
            i += 1;
            continue;
        }
        break;
    }
    let verb = toks.get(i).copied();
    if verb != Some("rm") && verb != Some("rmdir") {
        return Vec::new();
    }
    let mut after_dashdash = false;
    let mut out = Vec::new();
    for &t in &toks[i + 1..] {
        if !after_dashdash && t == "--" {
            after_dashdash = true;
            continue;
        }
        if !after_dashdash && t.len() > 1 && t.starts_with('-') {
            continue; // a flag
        }
        if let Some(name) = card_safe_basename(t) {
            out.push((name, t.to_string()));
        }
    }
    out
}

/// Card-safe display basename of a delete operand, or `None` when no trustworthy
/// basename can be read (glob / variable / quote / backtick). Kept card-local
/// (a small mirror of the pre-judge rule) to avoid a cross-module coupling.
fn card_safe_basename(tok: &str) -> Option<String> {
    if tok.contains(|c| matches!(c, '"' | '\'' | '`' | '\\' | '*' | '?' | '[')) {
        return None;
    }
    let body = strip_home_prefix(tok).unwrap_or(tok);
    if body.contains('$') {
        return None;
    }
    let trimmed = body.trim_end_matches('/');
    let name = trimmed.rsplit('/').next().unwrap_or(trimmed);
    if name.is_empty() || matches!(name, "~" | "." | ".." | "$HOME" | "${HOME}") {
        return None;
    }
    Some(name.to_string())
}

/// Resolve a delete operand to an ABSOLUTE path for inspection. `~`/`$HOME` →
/// `$HOME`; a relative path → joined to `cwd` when `cwd` is absolute; an absolute
/// path is taken as-is. `None` for anything unresolvable (a `$VAR` other than
/// HOME, or a relative path with no usable cwd). We do NOT canonicalise (that
/// follows symlinks); the path is used only for read-only `symlink_metadata`.
fn resolve_abs(tok: &str) -> Option<PathBuf> {
    if tok.contains(|c: char| matches!(c, '"' | '\'' | '`' | '\\' | '*' | '?' | '[')) {
        return None;
    }
    // Home-relative.
    if let Some(rest) = strip_home_prefix(tok) {
        let home = std::env::var_os("HOME")?;
        let mut p = PathBuf::from(home);
        let rest = rest.trim_start_matches('/');
        if !rest.is_empty() {
            p.push(rest);
        }
        return Some(p);
    }
    if tok.contains('$') {
        return None; // an unresolved variable — never guess.
    }
    let p = Path::new(tok);
    if p.is_absolute() {
        return Some(p.to_path_buf());
    }
    // Relative: only resolvable against an ABSOLUTE cwd (an empty/relative cwd is
    // the thin-context case — we cannot ground it, so we add no facts).
    None
}

/// Resolve a relative operand against `cwd` too (used by the public entry, which
/// has the cwd). Kept separate from [`resolve_abs`] so the token-only rules stay
/// unit-testable without a cwd.
fn resolve_abs_with_cwd(tok: &str, cwd: &Path) -> Option<PathBuf> {
    if let Some(p) = resolve_abs(tok) {
        return Some(p);
    }
    if tok.contains('$') || tok.contains(|c: char| matches!(c, '"' | '\'' | '`' | '\\' | '*' | '?' | '[')) {
        return None;
    }
    let p = Path::new(tok);
    if p.is_relative() && cwd.is_absolute() {
        return Some(cwd.join(p));
    }
    None
}

/// If `tok` begins with `$HOME`/`${HOME}`/`~` (followed by `/` or end), return the
/// remainder; else `None`.
fn strip_home_prefix(tok: &str) -> Option<&str> {
    for prefix in ["${HOME}", "$HOME", "~"] {
        if let Some(rest) = tok.strip_prefix(prefix) {
            if rest.is_empty() || rest.starts_with('/') {
                return Some(rest);
            }
        }
    }
    None
}

/// True for a filesystem root a card must never stat-walk (a bare system dir or
/// `$HOME` itself). Refusing these keeps the inspection from ever touching a huge
/// or sensitive tree.
fn is_sensitive_root(abs: &Path) -> bool {
    // A bare root or one-component system dir.
    let comps: Vec<_> = abs.components().collect();
    if comps.len() <= 1 {
        return true; // "/" or a bare component
    }
    if let Some(home) = std::env::var_os("HOME") {
        if abs == Path::new(&home) {
            return true; // $HOME itself
        }
    }
    let s = abs.to_string_lossy();
    const SENSITIVE: &[&str] = &[
        "/System", "/Library", "/usr", "/etc", "/bin", "/sbin", "/var", "/private/etc",
        "/Applications", // the folder itself (a specific app under it is fine)
        "/Volumes",
    ];
    // Refuse the sensitive dir ITSELF, not paths beneath it (deleting
    // /Applications/Owlka.app.pre-X is fine to inspect; /Applications is not).
    SENSITIVE.iter().any(|r| s == *r)
}

/// Inspect one resolved absolute path, read-only. NEVER panics.
fn inspect_path(display_name: &str, abs: &Path) -> TargetFacts {
    let rebuildable = detect_rebuildable(display_name, abs);
    let meta = std::fs::symlink_metadata(abs);
    let (kind, total_bytes, entry_count, count_capped) = match &meta {
        Err(_) => (TargetKind::Missing, None, None, false),
        Ok(m) if m.file_type().is_symlink() => (TargetKind::Symlink, None, None, false),
        Ok(m) if m.is_dir() => {
            let (bytes, count, capped) = dir_stats(abs);
            (TargetKind::Dir, Some(bytes), Some(count), capped)
        }
        Ok(m) => (TargetKind::File, Some(m.len()), None, false),
    };
    let age = meta.ok().and_then(|m| age_bucket(&m));
    // Supersession only makes sense for something that actually exists.
    let superseded_by = if kind == TargetKind::Missing {
        None
    } else {
        detect_supersession(abs)
    };
    TargetFacts {
        display_name: display_name.to_string(),
        kind,
        entry_count,
        count_capped,
        total_bytes,
        age,
        rebuildable,
        superseded_by,
    }
}

/// Bounded read-only directory size + entry count. Returns
/// `(total_bytes, entry_count, capped)`; `capped` is true when the walk hit
/// [`MAX_WALK_ENTRIES`]/[`MAX_WALK_DEPTH`], so the figures are a FLOOR. Symlinked
/// subdirs are counted as one entry but NOT descended into.
fn dir_stats(root: &Path) -> (u64, usize, bool) {
    let mut total: u64 = 0;
    let mut count: usize = 0;
    let mut capped = false;
    let mut stack: Vec<(PathBuf, usize)> = vec![(root.to_path_buf(), 0)];
    while let Some((dir, depth)) = stack.pop() {
        if count >= MAX_WALK_ENTRIES {
            capped = true;
            break;
        }
        let Ok(rd) = std::fs::read_dir(&dir) else { continue };
        for entry in rd.flatten() {
            if count >= MAX_WALK_ENTRIES {
                capped = true;
                break;
            }
            count += 1;
            let Ok(ft) = entry.file_type() else { continue };
            if ft.is_symlink() {
                continue; // count it, never follow it.
            }
            if ft.is_dir() {
                if depth + 1 < MAX_WALK_DEPTH {
                    stack.push((entry.path(), depth + 1));
                } else {
                    capped = true;
                }
            } else if let Ok(m) = entry.metadata() {
                total = total.saturating_add(m.len());
            }
        }
    }
    (total, count, capped)
}

/// Age bucket from a target's created (btime, when available) or modified time.
fn age_bucket(m: &std::fs::Metadata) -> Option<AgeBucket> {
    let t = m.created().or_else(|_| m.modified()).ok()?;
    let elapsed = SystemTime::now().duration_since(t).ok()?;
    let secs = elapsed.as_secs();
    Some(match secs {
        0..=600 => AgeBucket::ThisSession,
        601..=86_400 => AgeBucket::Today,
        86_401..=172_800 => AgeBucket::Yesterday,
        172_801..=2_592_000 => AgeBucket::DaysAgo(((secs / 86_400) as u32).max(2)),
        _ => AgeBucket::Weeks,
    })
}

/// Classify a rebuildable throwaway from the target's NAME/PATH — deterministic, no probe needed.
fn detect_rebuildable(name: &str, abs: &Path) -> Option<RebuildKind> {
    let n = name.trim_end_matches('/');
    let path = abs.to_string_lossy();
    if n == "__pycache__" || n.ends_with(".pyc") || n.ends_with(".pyo") {
        return Some(RebuildKind::PythonCache);
    }
    if n == "DerivedData" || path.contains("/DerivedData/") || path.contains("/DerivedData") {
        return Some(RebuildKind::XcodeDerived);
    }
    if n == "node_modules" {
        return Some(RebuildKind::NodeModules);
    }
    if matches!(n, "build" | "target" | "dist" | "out" | ".next" | ".parcel-cache") {
        return Some(RebuildKind::BuildOutput);
    }
    if n == ".cache" || n == "Caches" || path.contains("/Caches/") {
        return Some(RebuildKind::Cache);
    }
    None
}

/// Detect a NEWER sibling that supersedes `abs` (e.g. `abs` is
/// `Owlka.app.pre-0.1.41` and `Owlka.app` sits next to it, changed more
/// recently). Returns the superseding sibling's basename. Read-only + bounded (it
/// only strips a known "old-copy" suffix and stats the ONE candidate base — no
/// directory scan). The suffix families are the ones that MEAN "old copy":
/// `.pre-<x>`, `.old`, `.bak`, `.orig`, `.prev`, `~`, `.<yyyy-mm-dd>`.
fn detect_supersession(abs: &Path) -> Option<String> {
    let file_name = abs.file_name()?.to_str()?;
    let base = strip_old_copy_suffix(file_name)?;
    if base.is_empty() || base == file_name {
        return None;
    }
    let sibling = abs.with_file_name(base);
    let sib_meta = std::fs::symlink_metadata(&sibling).ok()?;
    let self_meta = std::fs::symlink_metadata(abs).ok()?;
    // The base must be NEWER (or equal) than the old copy to count as superseding.
    let sib_t = sib_meta.modified().ok()?;
    let self_t = self_meta.modified().ok()?;
    if sib_t >= self_t {
        Some(base.to_string())
    } else {
        None
    }
}

/// Strip a recognised "old copy" suffix, returning the base name it superseded.
/// `Owlka.app.pre-0.1.41` → `Owlka.app`; `settings.json.bak` → `settings.json`;
/// `notes~` → `notes`. `None` when no known old-copy suffix is present.
fn strip_old_copy_suffix(name: &str) -> Option<&str> {
    // `~` trailing (editor backup).
    if let Some(base) = name.strip_suffix('~') {
        if !base.is_empty() {
            return Some(base);
        }
    }
    // `.pre-<anything>` — the versioned-backup shape the user's Owlka.app.pre-0.1.41 used.
    if let Some(idx) = name.find(".pre-") {
        if idx > 0 {
            return Some(&name[..idx]);
        }
    }
    // Fixed suffixes.
    for suf in [".old", ".bak", ".orig", ".prev", ".backup"] {
        if let Some(base) = name.strip_suffix(suf) {
            if !base.is_empty() {
                return Some(base);
            }
        }
    }
    None
}

/// Human-readable byte size ("512 bytes", "4 KB", "12 MB", "1.3 GB").
fn human_bytes(b: u64) -> String {
    const KB: u64 = 1024;
    const MB: u64 = KB * 1024;
    const GB: u64 = MB * 1024;
    if b < KB {
        format!("{b} bytes")
    } else if b < MB {
        format!("{} KB", b / KB)
    } else if b < GB {
        format!("{} MB", b / MB)
    } else {
        format!("{:.1} GB", b as f64 / GB as f64)
    }
}

