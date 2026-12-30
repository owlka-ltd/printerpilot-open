//! Allowance-exhaustion detection + the model FALLBACK LADDER.
//!
//! WHY THIS EXISTS (the incident): the user's interactive Owlka session was on Fable 5 when his Fable
//! allowance ran out mid-work — "You've reached your Fable 5 limit. Run /usage-credits to continue or
//! switch models with /model." He still had Opus allowance, but the session was wedged because
//! switching required the interactive `/model` TUI he couldn't drive from the phone. Separately, the
//! gate's OWN internal spawns (card writer / investigator / grader / reviewer) hit the same per-model
//! caps and fast-fail HARD, which floors cards ("usage-cap starves cards").
//!
//! This module is the ONE shared vocabulary for both consumers:
//!   * [`detect_exhaustion_in_cli_failure`] — LOOSE matcher over a `claude`
//!     child's stderr/stdout, used where a spawn ALREADY failed (the context
//!     guarantees the text is an error report, so a looser match is safe).
//!   * [`detect_exhaustion_banner`] — STRICT line-shape matcher over live
//!     terminal pane text, used by the desktop's per-window sweep. Pane text
//!     is arbitrary (it can contain code or docs QUOTING these phrases —
//!     including this repo's own source), so the strict form requires the
//!     CLI's real banner shape: a line that STARTS with the refusal phrase
//!     AND carries the CLI's own follow-on advice on the same line.
//!   * [`exhaustion_fallback_models`] — the automatic ladder for INTERNAL
//!     spawns, per the settled model policy (reviewers = best available;
//!     card content = Sonnet-tier, NEVER upgraded to Opus): each model falls
//!     DOWN the cost ladder only, so an exhaustion can never silently move
//!     product spend UP a tier.
//!   * [`interactive_switch_candidates`] — the alternatives OFFERED ON THE
//!     CARD for an interactive session (down-chain from the capped model;
//!     the owner decides, so nothing switches without a tap).
//!
//! The catalog exception: the crate normally holds NO model policy (model
//! catalogs live in the engine leaves). The exhaustion ladder is deliberately
//! centralised HERE because every spawn call site (writer, investigator,
//! grader, verdict line, reviewer leg) needs the SAME ladder and the same
//! detection, and duplicating it per-leaf is how the two-pipelines class of
//! bug happens. It is a fallback-only table — no leaf's PRIMARY model pin
//! moves here.

/// Model FAMILIES, most→least capable. Deliberately NOT generations.
///
/// WHY NO VERSION NUMBER: this table used to name generations (`claude-opus-4-8`, `claude-fable-5`,
/// …). A generation goes stale SILENTLY the day the next one ships, and did — the ladder still pinned
/// Opus 4.8 long after Opus 5 was current, so every Opus fallback reached for a superseded model BY
/// NAME. Worse, the lookup was an exact string match, so a caller already on the current model
/// (`owlka-reviewer-legs` spawns `claude-opus-5`) matched NO arm and got an empty ladder: the stale
/// pin did not merely misname the fallback, it turned the reviewer's fallback off.
///
/// The `claude` CLI resolves a bare family word to the CURRENT model in that family, so the resolution
/// belongs to the CLI and nothing here needs a version. Verified against the live CLI (v2.1.231):
///   * `claude --print --model {fable,opus,sonnet,haiku}` — all four answer.
///   * The interactive `/model opus` receipts `Set model to Opus 5 and saved as your default` — the
///     exact "set model to" line [`detect_exhaustion_banner`] and the desktop's switch driver already
///     wait for, and it names the concrete model on screen, so the user still sees WHICH model he
///     moved to.
///   * the CLI's own `/model` picker is family-named (`Opus`, `Fable`,
///     `Sonnet`, `Haiku`) with the generation as a subtitle — a family word is
///     the CLI's vocabulary, not a shorthand we invented.
///
/// `the_ladder_names_no_model_generation` fails on any digit creeping back in.
pub const FABLE: &str = "fable";
pub const OPUS: &str = "opus";
pub const SONNET: &str = "sonnet";
pub const HAIKU: &str = "haiku";

/// The capability chain, most→least capable. Fallbacks only ever move DOWN it.
/// The display half is the family word too — the generation a card shows comes
/// from what the CLI actually printed (see [`titlecase_display`]), never from
/// a name held here, so nothing on a card can go stale either.
const CHAIN: &[(&str, &str)] = &[
    (FABLE, "Fable"),
    (OPUS, "Opus"),
    (SONNET, "Sonnet"),
    (HAIKU, "Haiku"),
];

/// Env kill-switch: set to any value to disable EVERY automatic exhaustion
/// fallback (internal spawns keep today's fail-hard behaviour) AND the
/// desktop's interactive-card sweep. One lever, both surfaces.
pub const ALLOWANCE_FALLBACK_DISABLE_ENV: &str = "OWLKA_ALLOWANCE_FALLBACK_DISABLE";

/// Is the allowance-fallback feature disabled via the env kill-switch?
pub fn allowance_fallback_disabled() -> bool {
    std::env::var_os(ALLOWANCE_FALLBACK_DISABLE_ENV).is_some()
}

/// A detected allowance exhaustion.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct AllowanceExhaustion {
    /// The capped model's display name as the CLI printed it (e.g. "Fable 5"),
    /// when the message named one. `None` for the generic "usage limit" shape.
    pub capped_display: Option<String>,
    /// The capped model's id, when the display name mapped to a known model.
    pub capped_model_id: Option<&'static str>,
    /// The human reset clause after "resets" (e.g. "3am" / "Jul 29 at 5pm"),
    /// when the message carried one.
    pub resets: Option<String>,
}

/// The family word for ANY way a model gets named here — a display name the
/// CLI printed ("Fable 5", "Opus 4.8", bare "Opus"), a fully-qualified id a
/// leaf pinned (`claude-sonnet-5`), or a bare family (`opus`). Case-insensitive.
///
/// Accepting all three shapes is the point, not convenience: the ladder is
/// consulted with whatever string the CALLER spawned with, and those pins move
/// independently of this file. The previous exact-match lookup returned "no
/// fallback" for every id it did not literally list, which is indistinguishable
/// from "this model has nowhere to fall" and is how the reviewer's fallback
/// went dead unnoticed. A family match cannot be broken by a caller's pin
/// moving to a newer generation.
pub fn family_of(model: &str) -> Option<&'static str> {
    let d = model.trim().to_ascii_lowercase();
    CHAIN.iter().map(|(f, _)| *f).find(|f| d.contains(*f))
}

/// Canonical display word for a family ("Opus" for `opus`). Used ONLY as a
/// last resort when the CLI's banner named no model — a card otherwise shows
/// the CLI's own words.
pub fn display_for_family(family: &str) -> Option<&'static str> {
    let f = family_of(family)?;
    CHAIN.iter().find(|(m, _)| *m == f).map(|(_, d)| *d)
}

/// The automatic fallback ladder for an INTERNAL spawn whose `model`'s
/// allowance is exhausted. Strictly DOWN the capability chain, so:
///   * a reviewer on Opus falls to Sonnet (still the best with allowance);
///   * card-content spawns on Sonnet fall to Haiku (never UP to Opus — the
///     never-Opus card policy holds even under exhaustion);
///   * Haiku has nowhere to fall (empty ladder → existing failure paths stand).
///
/// Families, not generations, throughout — see [`CHAIN`]. Naming a generation
/// in this doc would rot exactly the way the table itself did, and no test
/// reads prose, so keep the versions out of the comment too.
pub fn exhaustion_fallback_models(model_id: &str) -> &'static [&'static str] {
    // Explicit per-family, NOT "take N down the chain": Fable falls two steps
    // (Opus, then Sonnet) while Opus falls one, and Sonnet's single step to
    // Haiku is the never-Opus-for-card-content policy. A computed walk would
    // quietly re-derive a different table if the chain ever grew a tier.
    let Some(family) = family_of(model_id) else {
        return &[];
    };
    if family == FABLE {
        &[OPUS, SONNET]
    } else if family == OPUS {
        &[SONNET]
    } else if family == SONNET {
        &[HAIKU]
    } else {
        &[]
    }
}

/// The alternatives OFFERED ON THE INTERACTIVE CARD when a session's model is
/// capped: up to two models down-chain from the capped one, as (id, display)
/// pairs. The owner chooses — nothing switches automatically.
pub fn interactive_switch_candidates(capped_id: &str) -> Vec<(&'static str, &'static str)> {
    let Some(family) = family_of(capped_id) else {
        return Vec::new();
    };
    let Some(pos) = CHAIN.iter().position(|(m, _)| *m == family) else {
        return Vec::new();
    };
    CHAIN[pos + 1..].iter().take(2).map(|(m, d)| (*m, *d)).collect()
}

/// Extract the human reset clause following "resets " / "reset " on the same
/// line ("resets 3am", "resets Jul 29 at 5pm (Europe/London)"). Clamped short.
fn parse_resets(lower: &str, original: &str) -> Option<String> {
    for kw in ["resets ", "reset "] {
        if let Some(pos) = lower.find(kw) {
            let start = pos + kw.len();
            let rest = &original[start..];
            // PANIC-SAFE (sibling of the emoji crash): the `.min(48)` clamp is a BYTE index applied even to the
            // `find()` branch, so a clause whose 48th byte falls inside a multibyte char crashed here. This runs
            // on raw pane text and CLI stderr, both of which routinely carry `─`, `│` and emoji. Clamp to a real
            // char boundary instead.
            let end = rest
                .find(|c: char| c == '\n' || c == '.' || c == '│' || c == '┃')
                .unwrap_or(rest.len())
                .min(48);
            let end = (0..=end).rev().find(|i| rest.is_char_boundary(*i)).unwrap_or(0);
            let clause = rest[..end].trim();
            if !clause.is_empty() {
                return Some(clause.to_string());
            }
        }
    }
    None
}

/// Find the "<verb> your <NAME> limit" shape anywhere in `lower`, returning
/// the captured NAME segment (may be "usage" / "5-hour" / a model name).
fn captured_limit_name(lower: &str) -> Option<String> {
    for verb in ["reached your ", "hit your "] {
        let mut search_from = 0;
        while let Some(rel) = lower[search_from..].find(verb) {
            let pos = search_from + rel + verb.len();
            let rest = &lower[pos..];
            let line_end = rest.find('\n').unwrap_or(rest.len());
            let line = &rest[..line_end];
            if let Some(lim) = line.find(" limit") {
                let name = line[..lim].trim();
                // A sane model/limit name is short; a long capture means the
                // words happened to co-occur in prose — not the banner.
                if !name.is_empty() && name.len() <= 24 {
                    return Some(name.to_string());
                }
            }
            search_from = pos;
        }
    }
    None
}

/// LOOSE detection over a FAILED `claude` child's combined stderr/stdout.
/// Safe to be loose: the caller only reaches this with a spawn that already
/// exited non-zero (or a failure `detail` string), so the text is an error
/// report, not arbitrary prose.
pub fn detect_exhaustion_in_cli_failure(text: &str) -> Option<AllowanceExhaustion> {
    let lower = text.to_ascii_lowercase();
    let name = captured_limit_name(&lower);
    let generic = lower.contains("out of usage credits")
        || lower.contains("usage limit reached")
        || lower.contains("limit reached")
        || lower.contains("usage limit");
    if name.is_none() && !generic {
        return None;
    }
    let capped_model_id = name.as_deref().and_then(family_of);
    Some(AllowanceExhaustion {
        capped_display: name.map(titlecase_display),
        capped_model_id,
        resets: parse_resets(&lower, text),
    })
}

/// STRICT detection over live PANE text (the desktop's per-window sweep).
/// Requires the CLI's REAL banner shape so quoted phrases in code/docs on
/// screen cannot trip it:
///   * a line whose content (after trimming box-drawing/whitespace/the
///     `⎿`/`Error:` decorations) STARTS with "you've reached your" or
///     "you've hit your" and carries " limit" on the same line, AND
///   * the SAME line carries the CLI's own follow-on advice
///     ("/usage-credits", "switch models with /model", or "resets"), AND
///   * NO LATER line reports "set model to" (the switch already happened).
///
/// Scan is limited to the TAIL of the pane (last 40 lines) — the wedged state
/// keeps the banner near the input box; deep-scrollback history never mints.
pub fn detect_exhaustion_banner(pane_text: &str) -> Option<AllowanceExhaustion> {
    let lines: Vec<&str> = pane_text.lines().collect();
    let tail_start = lines.len().saturating_sub(40);
    let tail = &lines[tail_start..];
    let mut hit: Option<(usize, AllowanceExhaustion)> = None;
    for (i, raw) in tail.iter().enumerate() {
        let cleaned = raw
            .trim_start_matches(|c: char| {
                c.is_whitespace() || "⎿│┃╰╭>·⏺✻".contains(c)
            })
            .trim_start_matches("Error:")
            .trim_start();
        let lower = cleaned.to_ascii_lowercase();
        let starts = lower.starts_with("you've reached your")
            || lower.starts_with("you've hit your")
            || lower.starts_with("you have reached your");
        if !starts || !lower.contains(" limit") {
            continue;
        }
        let advice = lower.contains("/usage-credits")
            || lower.contains("switch models with /model")
            || lower.contains("resets")
            || lower.contains("upgrade");
        if !advice {
            continue;
        }
        let name = captured_limit_name(&lower);
        let capped_model_id = name.as_deref().and_then(family_of);
        hit = Some((
            i,
            AllowanceExhaustion {
                capped_display: name.map(titlecase_display),
                capped_model_id,
                resets: parse_resets(&lower, cleaned),
            },
        ));
    }
    let (banner_idx, exhaustion) = hit?;
    // The switch already happened if a LATER line reports it — never re-card.
    let already_switched = tail[banner_idx + 1..]
        .iter()
        .any(|l| l.to_ascii_lowercase().contains("set model to"));
    if already_switched {
        return None;
    }
    Some(exhaustion)
}

/// Restore display casing for a lowercased captured name ("opus 4.8" → "Opus
/// 4.8"). Casing ONLY — the words are the CLI's own.
///
/// This deliberately does NOT normalise through [`CHAIN`] any more. It used to, which was harmless
/// while the chain held generations and merely re-spelled the same string; now the chain holds
/// families it would rewrite the CLI's "Opus 4.8" to a bare "Opus" and put a less specific name on the
/// user's card than the CLI put on his screen. Whatever the limit banner named is what he reads.
fn titlecase_display(lower_name: String) -> String {
    let mut out = String::with_capacity(lower_name.len());
    let mut cap_next = true;
    for c in lower_name.chars() {
        if cap_next && c.is_ascii_alphabetic() {
            out.push(c.to_ascii_uppercase());
            cap_next = false;
        } else {
            out.push(c);
            if c == ' ' || c == '-' {
                cap_next = true;
            }
        }
    }
    out
}

