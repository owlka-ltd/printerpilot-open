"""PrinterPilot's Claude rules must not drift from Owlka's.

Owlka and PrinterPilot are different languages -- Rust and Python -- so "reuse" cannot mean linking the
crate. What it CAN mean is that the rules live in one place and a test fails the moment the copy drifts.
These are the two that are expensive to get wrong, and PrinterPilot's first attempt got the first one
wrong: it stripped the API key and nothing else, leaving four environment variables that divert the CLI
onto a metered path with no key present at all.

Source of truth: `owlka-desktop/src-tauri/crates/owlka-llm-spawn/src/{lib,allowance}.rs`.

IF OWLKA IS NOT CHECKED OUT, these SKIP rather than fail. That is a deliberate and narrow fail-open: the
PrinterPilot repo can be built on a machine that has no Owlka, and failing there would be a red build
nobody can fix, which is how a check gets deleted. The cost is bounded, because the lists are also pinned
by their own tests in `test_llm_claude_cli.py` -- this one guards against DIVERGENCE, not against the
lists being wrong in the first place.
"""
import re
from pathlib import Path

import pytest

from printerpilot_hub.llm.providers import claude_cli

OWLKA = Path.home() / "code/owlka-desktop/src-tauri/crates/owlka-llm-spawn/src"


def _rust(name: str) -> str:
    p = OWLKA / name
    if not p.is_file():
        pytest.skip(f"Owlka is not checked out at {p}; nothing to compare against")
    return p.read_text(encoding="utf-8", errors="replace")


def test_the_env_strip_list_matches_owlkas():
    """Owlka builds some of these names at runtime so the vendor token strings never appear verbatim in
    its source, so this reads the pieces rather than looking for the literals."""
    src = _rust("lib.rs")
    body = src[src.index("pub fn strip_env_names()"):]
    body = body[:body.index("\n}")]

    names = set(re.findall(r'"([A-Z][A-Z0-9_]+)"\.into\(\)', body))
    # The three assembled from parts, reconstructed the same way Owlka assembles them.
    if 'format!("{vendor}_API_{}", "KEY")' in body:
        names.add("ANTHROPIC_API_KEY")
    if 'format!("{vendor}_AUTH_{}", "TOKEN")' in body:
        names.add("ANTHROPIC_AUTH_TOKEN")
    if 'format!("AWS_BEARER_{}_BEDROCK", "TOKEN")' in body:
        names.add("AWS_BEARER_TOKEN_BEDROCK")

    assert names, "could not read any names out of Owlka's strip_env_names(); the test needs updating"
    extra = set(claude_cli.STRIP_ENV) - names
    assert not extra, (f"PrinterPilot strips {sorted(extra)} and Owlka does not. That is a DIFFERENCE between the two "
                       "implementations, which is a finding to be decided, not reconciled quietly in either direction.")
    missing = names - set(claude_cli.STRIP_ENV)
    assert not missing, (
        f"Owlka strips {sorted(missing)} and PrinterPilot does not. Each of these either carries an API "
        "token or redirects the CLI off the customer's subscription onto a metered path.")


def test_the_fallback_ladder_matches_owlkas():
    """Direction is the property that matters: down the cost chain only. A ladder that ever went UP would
    turn running out of allowance into a bigger bill, which is the opposite of the point."""
    src = _rust("allowance.rs")
    body = src[src.index("pub fn exhaustion_fallback_models"):]
    body = body[:body.index("\n}\n")]

    expected = {}
    for family, rungs in re.findall(r'family == (\w+)\s*\{\s*&\[([^\]]*)\]', body):
        expected[family.lower()] = tuple(r.strip().lower() for r in rungs.split(",") if r.strip())

    assert expected, "could not read Owlka's ladder; the test needs updating"
    for family, rungs in expected.items():
        assert claude_cli.FALLBACK_LADDER.get(family) == rungs, (
            f"Owlka falls {family} -> {rungs}, PrinterPilot falls "
            f"{claude_cli.FALLBACK_LADDER.get(family)}")


def test_the_ladder_only_ever_goes_down():
    """Pinned here as well as against Owlka, because this one is true on its own merits and must hold
    even on a machine where the comparison above skipped."""
    order = ["fable", "opus", "sonnet", "haiku"]
    for family, rungs in claude_cli.FALLBACK_LADDER.items():
        for rung in rungs:
            assert order.index(rung) > order.index(family), f"{family} -> {rung} is a step UP"


def test_a_pinned_model_id_still_finds_its_rung():
    """The ladder speaks in families; a configured model is a full id. Comparing those literally is the
    bug Owlka's comment calls out, and it would silently disable the whole fallback."""
    assert claude_cli.family_of("claude-sonnet-5-5") == "sonnet"
    assert claude_cli.family_of("claude-opus-5-5") == "opus"
    assert claude_cli.family_of("claude-haiku-4-5-20251001") == "haiku"
    assert claude_cli.fallback_models("claude-sonnet-5-5") == ("haiku",)
    assert claude_cli.fallback_models("gpt-4o") == ()


def test_a_bare_family_alias_finds_its_rung():
    """The subscription route now defaults to the alias "sonnet"; the ladder must still step down from it."""
    assert claude_cli.family_of("sonnet") == "sonnet"
    assert claude_cli.fallback_models("sonnet") == ("haiku",)
    assert claude_cli.fallback_models("opus")[0] == "sonnet"
    assert claude_cli.fallback_models("haiku") == ()


def test_the_exhaustion_markers_match_owlkas():
    src = _rust("allowance.rs")
    body = src[src.index("pub fn detect_exhaustion_in_cli_failure"):]
    body = body[:body.index("\n}")]
    theirs = set(re.findall(r'lower\.contains\("([^"]+)"\)', body))
    assert theirs, "could not read Owlka's exhaustion markers; the test needs updating"
    missing = theirs - set(claude_cli._EXHAUSTED_MARKERS)
    assert not missing, (
        f"Owlka recognises {sorted(missing)} as an allowance exhaustion and PrinterPilot does not, so "
        "those cases would be reported as a fault instead of falling to a smaller model.")


def test_the_ten_names_are_pinned_here_in_the_open():
    """The list written out, so a change to it is a visible edit to THIS file and not only to a constant. These are the
    names that divert the CLI onto a metered path or carry a token: with any of them present and no key at all, a spawn
    can be billed instead of using the subscription. This test does not need Owlka checked out."""
    assert set(claude_cli.STRIP_ENV) == {
        "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "AWS_BEARER_TOKEN_BEDROCK",
        "ANTHROPIC_BASE_URL", "ANTHROPIC_API_URL", "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX",
        "CLAUDE_CODE_ENTRYPOINT", "CLAUDECODE", "CLAUDE_CODE_SESSION"}
    assert len(claude_cli.STRIP_ENV) == 10


def test_every_one_of_them_is_actually_removed_from_the_spawn_environment(monkeypatch):
    for k in claude_cli.STRIP_ENV:
        monkeypatch.setenv(k, "x")
    env = claude_cli.ClaudeCLIProvider._env(None)
    assert not [k for k in claude_cli.STRIP_ENV if k in env]
