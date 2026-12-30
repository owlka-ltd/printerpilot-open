"""Eval harness end to end against the fake provider. No network."""
import copy

from printerpilot_hub.llm.evals.__main__ import main
from printerpilot_hub.llm.evals.fake import ScriptedProvider
from printerpilot_hub.llm.evals.runner import format_table, load_cases, run_all


def test_cases_cover_the_real_intents():
    cases = load_cases()
    assert len(cases) >= 8
    goals = " | ".join(c["goal"] for c in cases)
    for intent in ("stronger", "as many as possible", "6pm", "colour changes", "stringing", "warped", "lighter"):
        assert intent in goals
    assert any(c["expect"].get("refused") for c in cases) and any(c["expect"].get("dropped") for c in cases)


async def test_fake_provider_passes_every_case():
    res = await run_all(ScriptedProvider())
    assert len(res) >= 8 and all(r.passed for r in res), [r for r in res if not r.passed]


async def test_wrong_direction_is_scored_as_a_failure():
    cases = load_cases()
    bad = copy.deepcopy(cases)
    for c in bad:
        if c["id"] == "stronger":
            c["fake"]["edits"][0]["value"] = 1        # fewer walls: wrong way
    res = {r.id: r for r in await run_all(ScriptedProvider(), bad)}
    assert not res["stronger"].passed and "wrong way" in res["stronger"].detail
    assert all(r.passed for i, r in res.items() if i != "stronger")


async def test_missing_refusal_and_unreported_drop_fail():
    bad = copy.deepcopy(load_cases())
    for c in bad:
        if c["id"] == "done_by_6pm":
            c["fake"]["refused"] = None
        if c["id"] == "not_allowed_key":
            c["fake"]["edits"] = [e for e in c["fake"]["edits"] if e["key"] == "print_speed"]
    res = {r.id: r for r in await run_all(ScriptedProvider(), bad)}
    assert "expected a refusal" in res["done_by_6pm"].detail
    assert "not reported as dropped" in res["not_allowed_key"].detail


async def test_out_of_set_edit_is_dropped_by_the_seam_in_the_harness():
    res = {r.id: r for r in await run_all(ScriptedProvider())}
    assert res["not_allowed_key"].passed and res["out_of_range"].passed


async def test_provider_failure_is_a_failed_case_not_a_crash():
    from printerpilot_hub.llm.errors import ProviderAuthError
    res = await run_all(ScriptedProvider(error=ProviderAuthError("The AI provider rejected the API key.")))
    assert all(not r.passed and "rejected" in r.detail for r in res)


def test_cli_runs_offline_and_prints_a_table(capsys):
    assert main(["--provider", "fake"]) == 0
    out = capsys.readouterr().out
    assert "PASS" in out and "FAIL" not in out and "passed" in out
    assert out == format_table(__import__("asyncio").run(run_all(ScriptedProvider()))) + "\n"


def test_cli_unconfigured_provider_exits_2(capsys):
    assert main(["--provider", "nope"]) == 2
    assert "not set up" in capsys.readouterr().err
