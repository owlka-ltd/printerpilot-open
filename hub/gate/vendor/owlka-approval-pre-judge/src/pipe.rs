//! Split out of the pre-judge monolith (pure code movement, no behaviour
//! change). See `lib.rs` for the service overview.

use once_cell::sync::Lazy;
use regex::Regex;

use super::*;

// ── Pipe-to-shell computed facts (the J-8 mirror) ────────────────
//
// Live failure: a real ask — a first-party `curl -s
// https://downloads.example.com/mac/latest.json | python3 -c …` carded as "Run code straight from the
// internet without saving or checking it first" with ZERO concrete facts (no URL, no host, no
// interpreter) and maximal framing; the user could not tell what it was and declined his own release
// check. These facts are computed DETERMINISTICALLY from the command, exactly like the J-8 git facts:
// what could not be computed is stated as uncertainty, never invented, and the raw command is never
// echoed (hosts/paths only, query strings + userinfo stripped upstream — CARD-1 secret-safety).

/// The deterministic facts of one pipe-to-shell (download-and-run) command.
#[derive(Debug, Clone)]
pub(crate) struct PipeToShellFacts {
    /// The receiving interpreter token as matched (`sh`, `python3`, …).
    pub(crate) interpreter: String,
    /// True for the decode-then-execute shape (no fetch URL exists to name).
    pub(crate) obfuscated: bool,
    /// Every literal http(s) URL in the command, as card-safe host+path facts.
    pub(crate) urls: Vec<owlka_classifier::patterns::PipeFetchUrl>,
    /// The STRICT first-party verdict — the same predicate that decides the
    /// routing carve-out (`pipe_fetch_is_first_party`), so the stakes language
    /// and the route can never disagree.
    pub(crate) first_party: bool,
    /// True when the command carries top-level steps beyond the
    /// download-and-run pipeline itself (the stakes must disclose them).
    pub(crate) has_extra_steps: bool,
}

/// Parse the pipe-to-shell facts from a Bash command. `None` when the command
/// is not pipe-to-shell-shaped (the classifier's shared regexes decide — facts
/// and floor can never drift). Facts only; NEVER routes (GATE-1).
pub(crate) fn parse_pipe_to_shell(cmd: &str) -> Option<PipeToShellFacts> {
    let details = owlka_classifier::patterns::pipe_to_shell_details(cmd)?;
    let urls = if details.obfuscated {
        Vec::new()
    } else {
        owlka_classifier::patterns::pipe_fetch_urls(cmd)
    };
    let first_party =
        !details.obfuscated && owlka_classifier::patterns::pipe_fetch_is_first_party(cmd);
    let has_extra_steps = if details.obfuscated {
        false
    } else {
        pipe_has_extra_steps(cmd, &details.interpreter)
    };
    Some(PipeToShellFacts {
        interpreter: details.interpreter,
        obfuscated: details.obfuscated,
        urls,
        first_party,
        has_extra_steps,
    })
}

pub(crate) static FETCH_SEGMENT_RE: Lazy<Regex> =
    Lazy::new(|| Regex::new(r"^(?:curl|wget|fetch)\b").unwrap());

/// True when the command's top-level segments extend beyond the fetch →
/// interpreter pipeline itself (steps before the fetch, or after the
/// interpreter). Over-disclosure is the safe direction: when the shape cannot
/// be located confidently, any 3+-segment compound counts as "extra steps".
pub(crate) fn pipe_has_extra_steps(cmd: &str, interpreter: &str) -> bool {
    let segments = split_top_level_segments(cmd);
    let Some(fetch_idx) = segments.iter().position(|s| FETCH_SEGMENT_RE.is_match(s)) else {
        return segments.len() > 2;
    };
    let interp_idx = segments
        .iter()
        .enumerate()
        .skip(fetch_idx + 1)
        .find(|(_, s)| segment_starts_with_interpreter(s, interpreter))
        .map(|(i, _)| i);
    match interp_idx {
        Some(i) => fetch_idx > 0 || i + 1 < segments.len(),
        None => fetch_idx > 0 || segments.len() > 2,
    }
}

/// Does this top-level segment START with the given interpreter (optionally
/// behind `sudo` and/or a path prefix)? A plain token compare — no per-call
/// regex compilation on the pre-judge hot path.
pub(crate) fn segment_starts_with_interpreter(seg: &str, interpreter: &str) -> bool {
    let s = seg.trim_start();
    let s = s.strip_prefix("sudo ").map(str::trim_start).unwrap_or(s);
    let first = s.split_whitespace().next().unwrap_or("");
    let base = first.rsplit('/').next().unwrap_or(first);
    base == interpreter
}

/// Plain-English name of the receiving interpreter, for card prose.
pub(crate) fn interpreter_display(tok: &str) -> &'static str {
    match tok {
        "sh" | "bash" | "zsh" | "dash" | "ksh" | "fish" => "a shell",
        "python" | "python3" => "Python",
        "ruby" => "Ruby",
        "perl" => "Perl",
        "node" => "Node.js",
        _ => "a script runner",
    }
}

/// The display form of one download URL: `host/path?query` — the FULL computed
/// address fact, unredacted (path+query length-capped for readability only —
/// an ellipsis, never a drop).
///
/// Two old limiters are GONE:
///   * the "SCRUB_TRIGGERS" branch, which DROPPED the whole path when it
///     contained `/tmp/`, `/Users/` or `/.claude` — a dodge around the
///     now-DELETED display scrubber;
///   * the query-string strip (#202 MUST-FIX 1) — the amendment retires the display-hygiene clause, so
///     the query rides VERBATIM (`?arch=arm64` vs `?token=…` is exactly the context a customer needs).
pub(crate) fn pipe_url_display(u: &owlka_classifier::patterns::PipeFetchUrl) -> String {
    const MAX_TAIL: usize = 64;
    let mut tail = format!("{}{}", u.path, u.query);
    if tail.chars().count() > MAX_TAIL {
        tail = format!("{}…", tail.chars().take(MAX_TAIL).collect::<String>());
    }
    format!("{}{}", u.host, tail)
}

/// What kind of first-party source a host is, for the stakes line.
pub(crate) fn first_party_source_label(host: &str) -> &'static str {
    if owlka_classifier::patterns::host_is_trusted_download_host(host) {
        "a download server you trust"
    } else {
        "a GitHub account you trust"
    }
}

/// The resolved plain-English action for a pipe-to-shell command. Names the
/// host (allowed on a card) but NEVER the raw command.
pub(crate) fn pipe_resolved_action(p: &PipeToShellFacts) -> String {
    if p.obfuscated {
        return "Decode hidden text and run it as code on this computer".to_string();
    }
    let interp = interpreter_display(&p.interpreter);
    // For the third-party framing, name the first NON-first-party host — in a mixed command the danger is
    // the untrusted address, and naming whichever URL happens to come first would defame the trusted host
    // while hiding the real one (review finding).
    let named = p
        .urls
        .iter()
        .find(|u| !u.first_party)
        .or_else(|| p.urls.first());
    match named {
        Some(u) if p.first_party => format!(
            "Download a file from {host} ({label}) and run it with {interp}",
            host = u.host,
            label = first_party_source_label(&u.host),
        ),
        Some(u) => format!(
            "Download code from {host} and run it immediately, unchecked",
            host = u.host
        ),
        None => "Download code from the internet and run it without checking it first".to_string(),
    }
}

/// The stakes line for a pipe-to-shell command. Every figure is COMPUTED from
/// the command (the REAL host — userinfo spoofs resolved — plus path AND query
/// verbatim per CLARITY-1, the receiving interpreter, the strict first-party
/// verdict); anything uncomputable is stated as uncertainty, never invented.
/// First-party keeps honest framing (nothing can prove run-time content)
/// without the maximal scare; third-party framing stays strong.
pub(crate) fn pipe_stakes_line(p: &PipeToShellFacts) -> String {
    let interp = interpreter_display(&p.interpreter);
    let mut line = if p.obfuscated {
        format!(
            "This decodes hidden text on this computer and immediately runs the result using \
             {interp}. What would actually run is concealed inside the encoded text, so \
             nobody — including the assistant — can check it before it runs."
        )
    } else if p.urls.is_empty() {
        format!(
            "This runs something downloaded from the internet using {interp}, but the exact \
             address could not be read from this command, so what would run cannot be \
             confirmed. It needs a closer look before it runs."
        )
    } else {
        let shown: Vec<String> = p.urls.iter().take(2).map(|u| format!("\"{}\"", pipe_url_display(u))).collect();
        let mut list = shown.join(" and ");
        if p.urls.len() > 2 {
            list.push_str(&format!(" (and {} more address(es))", p.urls.len() - 2));
        }
        let mut s = format!(
            "This downloads from {list} and immediately runs whatever comes back, using {interp}."
        );
        if p.first_party {
            let first = &p.urls[0];
            s.push_str(&format!(
                " {host} is {label} — a first-party source this product already trusts to \
                 update this computer. A download-and-run step still executes whatever the server \
                 sends at that moment, so its exact content cannot be proven in advance.",
                host = first.host,
                label = first_party_source_label(&first.host),
            ));
        } else if p.urls.iter().all(|u| u.first_party) {
            // Every address IS first-party, but the strict verdict refused (shell expansion, a connection
            // override, an env prefix). Saying "not all of these are this project's own" here was false — the
            // pairing-code card said exactly that about a lone other-relay.example.com address.
            s.push_str(
                " The address is this project's own, but other parts of the command could \
                 change where the download really comes from, so that cannot be confirmed \
                 before it runs.",
            );
        } else if p.urls.iter().any(|u| u.first_party) {
            // MIXED hosts: some first-party, some not — a singular "that
            // address" would contradict a trusted address shown in the list.
            s.push_str(
                " Not all of these addresses are this project's own sources, and whatever \
                 they send would run on this computer immediately, without anyone checking it \
                 first — if any of it is harmful, it runs with your full user access.",
            );
        } else if p.urls.len() > 1 {
            s.push_str(
                " Those addresses are not this project's own sources, and whatever they \
                 send would run on this computer immediately, without anyone checking it first — \
                 if any of it is harmful, it runs with your full user access.",
            );
        } else {
            s.push_str(
                " That address is not one of this project's own sources, and whatever it \
                 sends would run on this computer immediately, without anyone checking it first — \
                 if it sends something harmful, it runs with your full user access.",
            );
        }
        s
    };
    if p.has_extra_steps {
        line.push_str(
            " This command also carries further steps beyond the download-and-run part; one \
             approval covers all of them.",
        );
    }
    line
}

// ── READ-ONLY FIRST-PARTY FETCH RECEIPT ────────────────

/// The decisions-feed receipt for a PROVEN read-only fetch of first-party
/// infrastructure. States the actual computed facts in plain English: the
/// first-party address(es) fetched, how the response is processed (printed /
/// filtered / parsed), and that it was auto-approved as read-only with no card.
pub(crate) fn read_only_fetch_receipt(
    f: &owlka_classifier::patterns::ReadOnlyFirstPartyFetch,
) -> String {
    use owlka_classifier::patterns::ReadOnlySink;
    let addr = {
        let shown: Vec<String> = f
            .targets
            .iter()
            .take(2)
            .map(|u| format!("\"{}\"", pipe_url_display(u)))
            .collect();
        let mut list = shown.join(" and ");
        if f.targets.len() > 2 {
            list.push_str(&format!(" (and {} more)", f.targets.len() - 2));
        }
        list
    };
    let source = f
        .targets
        .first()
        .map(|u| first_party_source_label(&u.host))
        .unwrap_or("this project's own source");
    let processing = match &f.sink {
        ReadOnlySink::Stdout => "prints the response to the terminal".to_string(),
        ReadOnlySink::Filter(word) => {
            format!("reads the response through \"{word}\" and prints the result")
        }
        ReadOnlySink::PythonParse => {
            "reads the response into a small parse-only script that only prints text".to_string()
        }
    };
    format!(
        "Read-only fetch of {addr} ({source}) — {processing}. Nothing is downloaded to run, nothing is written outside the terminal, and no code from the response is executed, so this only reads. Auto-approved as read-only — no card was raised."
    )
}
