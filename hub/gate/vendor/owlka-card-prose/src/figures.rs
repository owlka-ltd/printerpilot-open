//! EVERY NUMBER ON A CARD DESCRIBES THE ACTUAL PROPOSAL, not the category it
//! comes from.
//!
//! # The defect this closes
//!
//! The owner was told there were **71 saved app builds totalling 5GB**, and that
//! **67** of them would be deleted. Both numbers are true, and the pairing is
//! misleading: 5GB is what you free by deleting ALL of them, including the four
//! kept as the rollback path. The four kept are 0.31GB, so the proposal actually
//! frees 4.66GB. His correction, which is the target shape:
//!
//! # The rule
//!
//! When an action operates on a SUBSET, its figures are the SUBSET'S OWN: what
//! is kept, what goes, and what that specifically frees or costs. Quoting the
//! enclosing total overstates the benefit and reads as a sales figure rather
//! than a fact — on a surface whose entire job is to stop a reflexive yes, that
//! is the worst possible direction to be wrong in.
//!
//! The enclosing figure is not BANNED. It is banned BARE. "5GB across all 71
//! saved builds, of which this removes 4.66GB" is honest and often useful;
//! "5GB" sitting next to "delete 67" is not.
//!
//! # Whole-set actions are untouched
//!
//! When the action takes everything, the total IS the proposal's figure and must
//! still be quotable plainly. [`ProposalScope::is_subset`] is false there and
//! the requirement carries nothing — a fix that shrank a whole-set figure would
//! be the same defect pointing the other way.

/// What the action touches, measured against what it sits inside.
#[derive(Debug, Clone, Default, PartialEq)]
pub struct ProposalScope {
    /// What these things are, in the owner's terms ("saved app builds").
    pub noun: String,
    /// How many the action touches.
    pub touched_count: usize,
    /// How many there are in the enclosing set.
    pub total_count: usize,
    /// Bytes the action actually frees.
    pub touched_bytes: Option<u64>,
    /// Bytes of the whole enclosing set.
    pub total_bytes: Option<u64>,
}

impl ProposalScope {
    /// True when the action takes only part of the enclosing set — the only
    /// case in which the enclosing figures can mislead.
    pub fn is_subset(&self) -> bool {
        self.total_count > self.touched_count && self.touched_count > 0
    }

    pub fn kept_count(&self) -> usize {
        self.total_count.saturating_sub(self.touched_count)
    }

    pub fn kept_bytes(&self) -> Option<u64> {
        match (self.total_bytes, self.touched_bytes) {
            (Some(t), Some(x)) => Some(t.saturating_sub(x)),
            _ => None,
        }
    }

    /// The computed-facts block handed to the writer, phrased so the proposal's
    /// own figures are the easy thing to write and the total is explicitly
    /// labelled as the thing the action does NOT do.
    pub fn facts_block(&self) -> String {
        if !self.is_subset() {
            return match (self.total_count, self.total_bytes) {
                (n, Some(b)) if n > 0 => format!(
                    "FIGURES FOR THIS PROPOSAL (computed): all {n} {} — {}\n",
                    self.noun,
                    human(b)
                ),
                _ => String::new(),
            };
        }
        let mut out = String::from("FIGURES FOR THIS PROPOSAL (computed — use THESE, not the totals):\n");
        out.push_str(&format!(
            "  this touches {} of {} {} and KEEPS {}\n",
            self.touched_count,
            self.total_count,
            self.noun,
            self.kept_count()
        ));
        if let (Some(x), Some(t)) = (self.touched_bytes, self.total_bytes) {
            out.push_str(&format!(
                "  it frees {} — NOT {}, which is the figure for all {} of them and is \
                 not what is being proposed\n",
                human(x),
                human(t),
                self.total_count
            ));
            if let Some(k) = self.kept_bytes() {
                out.push_str(&format!("  the {} kept are {}\n", self.kept_count(), human(k)));
            }
        }
        out
    }

    /// The requirement the composition guard holds the card to.
    pub fn requirement(&self) -> FigureRequirement {
        if !self.is_subset() {
            // The total IS the proposal's figure. Nothing is restricted.
            return FigureRequirement::default();
        }
        let mut enclosing: Vec<f64> = vec![self.total_count as f64];
        let mut proposal: Vec<f64> = vec![self.touched_count as f64, self.kept_count() as f64];
        if let Some(t) = self.total_bytes {
            enclosing.push(round2(gib(t)));
        }
        if let Some(x) = self.touched_bytes {
            proposal.push(round2(gib(x)));
        }
        if let Some(k) = self.kept_bytes() {
            proposal.push(round2(gib(k)));
        }
        FigureRequirement {
            enclosing,
            proposal,
            proposal_summary: self.proposal_summary(),
        }
    }

    fn proposal_summary(&self) -> String {
        match (self.touched_bytes, self.total_bytes) {
            (Some(x), Some(t)) => format!(
                "it removes {} of {} {} (keeping {}) and frees {}; {} is the figure for \
                 ALL of them, which is not what is proposed",
                self.touched_count,
                self.total_count,
                self.noun,
                self.kept_count(),
                human(x),
                human(t)
            ),
            _ => format!(
                "it removes {} of {} {}, keeping {}",
                self.touched_count,
                self.total_count,
                self.noun,
                self.kept_count()
            ),
        }
    }
}

/// Max sibling entries scanned when measuring the enclosing set. Bounded so a
/// huge folder can never stall the card path (this runs on the background seam,
/// but must still be fast and panic-free).
const MAX_SIBLINGS: usize = 400;
/// Max recursion depth when sizing one entry.
const MAX_DEPTH: usize = 3;

/// LIVE PRODUCER: measure what a delete-shaped command touches against the set
/// it sits inside.
///
/// `None` unless the command names TWO OR MORE targets sharing one parent — a
/// single target has no "enclosing set" to be confused with, and a command
/// spanning several folders has no single one. Read-only `std::fs` throughout;
/// no subprocess, no mutation, symlinks never followed into.
pub fn scope_for_command(command: &str, cwd: &std::path::Path) -> Option<ProposalScope> {
    let touched = crate::target_inspect::delete_target_paths(command, cwd);
    if touched.len() < 2 {
        return None;
    }
    let parent = touched.first()?.parent()?.to_path_buf();
    if !touched.iter().all(|p| p.parent() == Some(parent.as_path())) {
        return None;
    }
    // The enclosing set is the siblings of the SAME KIND: when every target
    // shares an extension, only entries with that extension count. Otherwise a
    // folder holding one archive and forty notes would report forty-one, and
    // the "of N" would be nonsense.
    let ext = shared_extension(&touched);
    let mut total_count = 0usize;
    let mut total_bytes = 0u64;
    let entries = std::fs::read_dir(&parent).ok()?;
    for entry in entries.take(MAX_SIBLINGS).flatten() {
        let p = entry.path();
        if ext.is_some() && extension_of(&p) != ext {
            continue;
        }
        total_count += 1;
        total_bytes = total_bytes.saturating_add(size_of(&p, 0));
    }
    let touched_bytes: u64 = touched.iter().map(|p| size_of(p, 0)).sum();
    if total_count < touched.len() {
        return None; // the scan disagrees with the command; report nothing.
    }
    Some(ProposalScope {
        noun: match &ext {
            Some(e) => format!("{e} items in that folder"),
            None => "items in that folder".to_string(),
        },
        touched_count: touched.len(),
        total_count,
        touched_bytes: Some(touched_bytes),
        total_bytes: Some(total_bytes),
    })
}

fn extension_of(p: &std::path::Path) -> Option<String> {
    p.extension().map(|e| e.to_string_lossy().to_lowercase())
}

fn shared_extension(paths: &[std::path::PathBuf]) -> Option<String> {
    let first = extension_of(paths.first()?)?;
    paths
        .iter()
        .all(|p| extension_of(p).as_deref() == Some(first.as_str()))
        .then_some(first)
}

/// Bounded, symlink-safe size of one entry.
fn size_of(p: &std::path::Path, depth: usize) -> u64 {
    let Ok(md) = std::fs::symlink_metadata(p) else { return 0 };
    if md.file_type().is_symlink() {
        return 0; // never followed
    }
    if md.is_file() {
        return md.len();
    }
    if !md.is_dir() || depth >= MAX_DEPTH {
        return 0;
    }
    let Ok(rd) = std::fs::read_dir(p) else { return 0 };
    rd.take(MAX_SIBLINGS)
        .flatten()
        .map(|e| size_of(&e.path(), depth + 1))
        .fold(0u64, |a, b| a.saturating_add(b))
}

/// Which figures the card may state plainly and which it may not.
#[derive(Debug, Clone, Default, PartialEq)]
pub struct FigureRequirement {
    /// Values that describe the ENCLOSING set. Legal only when the sentence
    /// carrying them says so.
    pub enclosing: Vec<f64>,
    /// Values that describe the PROPOSAL. Always legal, and a value that is
    /// both (a whole-set action, or a coincidence of arithmetic) is never
    /// treated as an enclosing figure.
    pub proposal: Vec<f64>,
    /// The proposal's own figures in words, for the regenerate hint — the
    /// writer is handed the right numbers, never merely told the wrong ones.
    pub proposal_summary: String,
}

/// Words that turn an enclosing figure into an honest one by naming its scope.
const SCOPE_QUALIFIERS: &[&str] = &[
    "all ", "altogether", "in total", "total of", "across", "combined", "every ",
    "everything", "of which", "including", "overall", "the whole", "entire",
];

impl FigureRequirement {
    pub fn is_empty(&self) -> bool {
        self.enclosing.is_empty()
    }

    /// `Some(hint)` when the text quotes an enclosing-set figure BARE.
    ///
    /// A figure is bare when the sentence carrying it names no scope. Checking
    /// per SENTENCE rather than per body is what makes "5GB across all 71 saved
    /// builds, of which this frees 4.66GB" legal while "this frees 5GB" is not.
    pub fn bare_enclosing_figure(&self, text: &str) -> Option<String> {
        if self.is_empty() {
            return None;
        }
        for sentence in text.split(|c| matches!(c, '.' | ';' | '\n')) {
            let lower = sentence.to_lowercase();
            if SCOPE_QUALIFIERS.iter().any(|q| lower.contains(q)) {
                continue;
            }
            for value in numbers_in(sentence) {
                if self.proposal.iter().any(|p| close(*p, value)) {
                    continue; // it is the proposal's own figure
                }
                if self.enclosing.iter().any(|e| close(*e, value)) {
                    return Some(format!(
                        "The card states a figure that describes everything of this kind on \
                         the computer, not what this step actually does — which overstates it. \
                         The proposal's own figures are: {}. State those, or say plainly \
                         which set a total is measured over.",
                        self.proposal_summary
                    ));
                }
            }
        }
        None
    }
}

/// Every number in a fragment, including decimals, ignoring any unit suffix.
fn numbers_in(s: &str) -> Vec<f64> {
    let mut out = Vec::new();
    let mut cur = String::new();
    for c in s.chars() {
        if c.is_ascii_digit() || (c == '.' && !cur.is_empty()) {
            cur.push(c);
        } else {
            push_num(&mut out, &mut cur);
        }
    }
    push_num(&mut out, &mut cur);
    out
}

fn push_num(out: &mut Vec<f64>, cur: &mut String) {
    let t = cur.trim_end_matches('.');
    if let Ok(v) = t.parse::<f64>() {
        out.push(v);
    }
    cur.clear();
}

/// Two figures are the same figure when they round to the same thing a card
/// would print. Deliberately loose: a card writes "5GB" for 5.02GB.
fn close(a: f64, b: f64) -> bool {
    (a - b).abs() <= 0.06 * a.abs().max(1.0)
}

fn gib(bytes: u64) -> f64 {
    bytes as f64 / 1_073_741_824.0
}

fn round2(v: f64) -> f64 {
    (v * 100.0).round() / 100.0
}

fn human(bytes: u64) -> String {
    let g = gib(bytes);
    if g >= 1.0 {
        format!("{g:.2}GB")
    } else {
        format!("{:.0}MB", bytes as f64 / 1_048_576.0)
    }
}

