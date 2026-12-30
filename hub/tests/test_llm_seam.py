"""The seam: typed output only, nothing unexpected gets through. Fake provider, no network."""
import dataclasses
import re
import typing

import pytest

from printerpilot_hub.llm import (AllowedSpec, CapabilityMissing, Context, JudgeQuestion, explain, judge, propose)
from printerpilot_hub.llm.capabilities import Capability, ModelCapabilities
from printerpilot_hub.llm.errors import OutputError
from printerpilot_hub.llm.evals.fake import ScriptedProvider
from printerpilot_hub.llm.seam import PROPOSE_SCHEMA, VERDICT_SCHEMA
from printerpilot_hub.llm.types import DroppedEdit, Proposal, SettingEdit, Verdict

FORBIDDEN = re.compile(r"gcode|g_code|command|cmd|shell|script|path|file|exec|macro|bash|url", re.I)


def ctx():
    return Context(settings={"print_speed": 100, "wall_loops": 2},
                   allowed={"print_speed": AllowedSpec("number", 20, 300), "wall_loops": AllowedSpec("int", 1, 10),
                            "bed_temp": AllowedSpec("number", 0, 110), "infill": AllowedSpec("choice", choices=("gyroid", "grid")),
                            "flush": AllowedSpec("bool")})


def fields_of(cls, seen=None):
    """Every field name reachable from a dataclass, through nested dataclasses and generics."""
    seen = seen if seen is not None else set()
    if cls in seen:
        return []
    seen.add(cls)
    out = []
    hints = typing.get_type_hints(cls)
    for f in dataclasses.fields(cls):
        out.append((cls.__name__, f.name))
        stack = [hints[f.name]]
        while stack:
            t = stack.pop()
            if dataclasses.is_dataclass(t):
                out += fields_of(t, seen)
            stack += list(typing.get_args(t))
    return out


def test_no_return_type_can_carry_a_raw_command():
    """THE safety test: a future field that could hold G-code, a shell string, a path or a command fails CI."""
    names = []
    for cls in (Proposal, SettingEdit, DroppedEdit, Verdict):
        names += fields_of(cls)
    assert {n for _, n in names} >= {"edits", "key", "value", "why", "dropped", "answer"}   # the walk really ran
    bad = [(c, n) for c, n in names if FORBIDDEN.search(n)]
    assert not bad, bad
    # and the typed value cannot be an arbitrary object
    assert typing.get_type_hints(SettingEdit)["value"] == float | int | bool | str


def test_schemas_sent_to_the_model_offer_no_command_field():
    def props(s):
        out = []
        if isinstance(s, dict):
            for k, v in s.get("properties", {}).items():
                out.append(k)
                out += props(v)
            if "items" in s:
                out += props(s["items"])
        return out
    names = props(PROPOSE_SCHEMA) + props(VERDICT_SCHEMA)
    assert names and not [n for n in names if FORBIDDEN.search(n)]


def good(edits, **kw):
    return {"edits": edits, "rationale": "r", "confidence": 0.7, "refused": None, **kw}


async def test_valid_edits_pass_through_with_their_reasons():
    p = ScriptedProvider(json_out=good([{"key": "print_speed", "value": 150, "why": "faster"},
                                        {"key": "wall_loops", "value": 4.0, "why": "stronger"},
                                        {"key": "infill", "value": "gyroid", "why": "x"},
                                        {"key": "flush", "value": True, "why": "y"}]))
    r = await propose(ctx(), "go", provider=p)
    assert [(e.key, e.value) for e in r.edits] == [("print_speed", 150), ("wall_loops", 4), ("infill", "gyroid"), ("flush", True)]
    assert isinstance(r.edits[1].value, int) and r.dropped == [] and r.confidence == 0.7


async def test_unknown_key_dropped_and_reported():
    p = ScriptedProvider(json_out=good([{"key": "gcode", "value": 1, "why": ""},
                                        {"key": "print_speed", "value": 150, "why": ""}]))
    r = await propose(ctx(), "go", provider=p)
    assert [e.key for e in r.edits] == ["print_speed"]
    assert [d.key for d in r.dropped] == ["gcode"] and "may be changed" in r.dropped[0].reason


async def test_out_of_range_is_dropped_not_clamped():
    p = ScriptedProvider(json_out=good([{"key": "print_speed", "value": 9999, "why": ""},
                                        {"key": "wall_loops", "value": 0, "why": ""}]))
    r = await propose(ctx(), "go", provider=p)
    assert r.edits == [] and {d.key for d in r.dropped} == {"print_speed", "wall_loops"}


@pytest.mark.parametrize("key,value", [
    ("print_speed", "G28"), ("print_speed", True), ("print_speed", float("nan")), ("wall_loops", 2.5),
    ("infill", "M104 S300"), ("infill", 3), ("flush", "yes"), ("flush", 1), ("print_speed", None),
    ("print_speed", {"a": 1}), ("print_speed", [1])])
async def test_wrong_type_or_raw_string_values_are_dropped(key, value):
    p = ScriptedProvider(json_out=good([{"key": key, "value": value, "why": ""}]))
    r = await propose(ctx(), "go", provider=p)
    assert r.edits == [] and [d.key for d in r.dropped] == [key]


async def test_duplicate_key_and_malformed_items_dropped():
    p = ScriptedProvider(json_out=good([{"key": "print_speed", "value": 110, "why": ""},
                                        {"key": "print_speed", "value": 120, "why": ""}, "M112", {"value": 3}]))
    r = await propose(ctx(), "go", provider=p)
    assert [e.value for e in r.edits] == [110] and len(r.dropped) == 3


async def test_refusal_carries_no_edits():
    p = ScriptedProvider(json_out=good([{"key": "print_speed", "value": 110, "why": ""}], refused="Cannot do that."))
    r = await propose(ctx(), "go", provider=p)
    assert r.refused == "Cannot do that." and r.edits == [] and r.dropped[0].reason == "the model also refused"


async def test_garbage_model_output_is_a_refusal_not_a_crash():
    r = await propose(ctx(), "go", provider=ScriptedProvider(error=OutputError("not JSON", "")))
    assert r.refused == "not JSON" and r.edits == []
    r = await propose(ctx(), "go", provider=ScriptedProvider(json_out={"edits": "rm -rf /", "confidence": "high"}))
    assert r.edits == [] and r.confidence == 0.0


async def test_the_goal_and_context_reach_the_model_as_data():
    p = ScriptedProvider(json_out=good([]))
    await propose(ctx(), "make it stronger", provider=p)
    sent = p.calls[0][1]
    assert "make it stronger" in sent and "print_speed" in sent


async def test_explain_returns_prose():
    p = ScriptedProvider(text="  It is warming up.  ")
    assert await explain(ctx(), "why?", provider=p) == "It is warming up."


NOVISION = ModelCapabilities(vision=False, structured_output=True, provider="deepseek", model="deepseek-chat")
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 20


async def test_judge_without_vision_raises_and_never_guesses():
    p = ScriptedProvider(capabilities=NOVISION, image_out='{"answer":"yes","confidence":1,"rationale":"x"}')
    with pytest.raises(CapabilityMissing) as ei:
        await judge(PNG, JudgeQuestion("Is it warped?"), provider=p)
    e = ei.value
    assert e.capability == "vision" and "deepseek-chat" in e.reason and "image support" in e.fix
    assert p.calls == []        # nothing was sent anywhere, not even text-only


async def test_judge_typed_verdict():
    p = ScriptedProvider(image_out='```json\n{"answer":"yes","confidence":0.9,"rationale":"Corner lifted."}\n```')
    v = await judge(PNG, JudgeQuestion("Is it warped?"), provider=p)
    assert (v.answer, v.confidence, v.rationale) == ("yes", 0.9, "Corner lifted.")


async def test_judge_answer_outside_options_becomes_unsure():
    p = ScriptedProvider(image_out='{"answer":"maybe","confidence":1,"rationale":"x"}')
    assert (await judge(PNG, JudgeQuestion("q", ("yes", "no")), provider=p)).answer == "unsure"
    p = ScriptedProvider(image_out="not json")
    assert (await judge(PNG, JudgeQuestion("q"), provider=p)).answer == "unsure"


def test_requires_names_each_missing_capability():
    for cap in Capability:
        with pytest.raises(CapabilityMissing) as ei:
            ModelCapabilities(provider="p", model="m").requires(cap)
        assert ei.value.capability == cap.value and ei.value.fix
    ModelCapabilities(vision=True).requires(Capability.VISION)


async def test_default_comes_from_config_not_code():
    from printerpilot_hub.llm.errors import NotConfigured
    with pytest.raises(NotConfigured):
        await propose(ctx(), "go")        # no provider passed, none configured
