"""Generating a part: the model writes a script, the sandbox runs it, and only what builds AND passes the printability checks
is stored or shown. Real kernel, real sandbox, scripted model.

THREAT MODEL: accidents (a script that errors, loops, or makes something unprintable); see cad/sandbox.py. Mutation notes are
on the tests that pin a rule, each run alone against an empty bytecode cache."""
import pytest

import cad_helpers as H
from ask_helpers import SeqProvider
from printerpilot_hub.ask import generate as G
from printerpilot_hub.ask.tools import Tool, ToolContext, ToolError, ToolRegistry, ToolResult
from printerpilot_hub.cad import sandbox
from printerpilot_hub.cad.service import CadError, CadService

H.require_kernel(module_level=True)
H.require_inprocess_kernel(module_level=True)
_ok, _why = sandbox.available()
if not _ok:
    pytest.skip(_why, allow_module_level=True)

ENTRY = {"id": "a1", "name": "A1", "family": "bambu", "brand": "bambu", "model": "a1", "shape": "bedslinger"}
BOX = "from build123d import *\nwith BuildPart() as p:\n    Box(20, 10, 5)\nresult = p.part\n"
BROKEN = "from build123d import *\nx = 1 / 0\nresult = Box(1, 1, 1)\n"
THIN = "from build123d import *\nresult = Box(100, 100, 0.3)\n"
TWO = "from build123d import *\nresult = [Box(10, 10, 10), Pos(30, 0, 0) * Box(10, 10, 10)]\n"
LOOP = "from build123d import *\nwhile True:\n    pass\n"
KW = {"cpu_s": 40}


def reply(script, *, title="Test part", summary="A small block.", pieces=1, questions=()):
    return {"title": title, "summary": summary, "pieces": pieces, "script": script, "questions": list(questions)}


@pytest.fixture
async def svc(tmp_path):
    s = CadService(tmp_path / "cad", H.kernel(), bed_lookup=lambda e: (H.A1_BED, None))
    yield s
    await s.close()


def designs(svc):
    return svc.store.count()


# ------------------------------------------------------------------------------------------------ one part, checked and stored
async def test_a_script_becomes_a_stored_checked_design_with_measured_numbers(svc):
    p = SeqProvider(reply(BOX, summary="A small block."))
    o = await G.generate_part(p, svc, "a small block", entry=ENTRY, **KW)
    assert o.ok and o.revision and designs(svc) == 1 and len(p.calls) == 1
    rev = o.revision
    assert rev["ready"] and rev["source"] == "ai" and rev["dimensions_mm"] == [20.0, 10.0, 5.0]
    assert rev["files"] and {"step", "stl"} <= set(rev["files"])
    assert o.message == "Built Test part: 20 x 10 x 5 mm, 1 piece, 1.0 cm\u00b3 of plastic, checked for printing."
    assert rev["part"]["generated"]["script"] == BOX
    assert svc.store.file(rev["design"], rev["revision"], "stl").stat().st_size > 0


async def test_the_part_is_put_on_the_bed_whatever_the_script_did(svc):
    """The script centres its box on the origin, so half of it is below Z=0. It is moved to sit on the bed, or the base check
    would measure nothing touching it. MUTATION: remove the `Pos(...) * shape` line in sandbox_child.py."""
    o = await G.generate_part(SeqProvider(reply(BOX)), svc, "a block", entry=ENTRY, **KW)
    m = svc.store.revision(o.revision["design"], o.revision["revision"])["checks"]["metrics"]
    assert m["min_mm"][2] == pytest.approx(0.0, abs=1e-3) and m["base_area_mm2"] == pytest.approx(200.0, rel=0.01)


# ------------------------------------------------------------------------------------------------ failures go back to the model
async def test_a_script_that_fails_is_sent_back_with_the_reason_and_the_fixed_one_is_used(svc):
    p = SeqProvider(reply(BROKEN), reply(BOX))
    o = await G.generate_part(p, svc, "a block", entry=ENTRY, **KW)
    assert o.ok and [a.stage for a in o.attempts] == ["sandbox"] and designs(svc) == 1
    second = p.calls[1][1]
    assert "IT FAILED" in second and "ZeroDivisionError" in second and "(line 2)" in second and "x = 1 / 0" in second


async def test_a_part_that_builds_but_fails_the_printability_checks_is_never_stored_or_shown(svc):
    """The point of the whole design. MUTATION: in generate_part, skip the `if not chk.ev["ready"]` branch: the 0.3 mm plate
    is stored and this fails."""
    p = SeqProvider(reply(THIN))
    o = await G.generate_part(p, svc, "a very thin plate", entry=ENTRY, **KW)
    assert not o.ok and o.revision is None and designs(svc) == 0
    assert len(p.calls) == G.MAX_ATTEMPTS and all(a.stage == "checks" for a in o.attempts)
    assert "printability checks" in p.calls[1][1]
    assert "I could not get a printable design" in o.message and "3 tries" in o.message


async def test_a_failing_part_is_repaired_when_the_model_fixes_what_the_checker_said(svc):
    o = await G.generate_part(SeqProvider(reply(THIN), reply(BOX)), svc, "a plate", entry=ENTRY, **KW)
    assert o.ok and [a.stage for a in o.attempts] == ["checks"] and designs(svc) == 1


async def test_commit_refuses_a_part_that_failed_its_checks_even_if_a_caller_forgets_to_look(svc):
    """The gate is in the store path too. MUTATION: delete the `if not chk.ev["ready"]` guard in commit_generated."""
    res = await sandbox.run_script_async(THIN, **KW)
    chk = await svc.check_generated(res.files["step"], 1, ENTRY)
    res.cleanup()
    assert not chk.ev["ready"]
    with pytest.raises(CadError):
        await svc.commit_generated(chk, name="x", script=THIN, pieces=1, intent="x", ai={}, entry=ENTRY)
    chk.discard()
    assert designs(svc) == 0


async def test_a_runaway_script_is_stopped_reported_and_retried_without_hanging_the_hub(svc):
    """The runaway is stopped by its PROCESSOR-time budget, not the wall clock: CPU time only accrues while the script actually
    runs, so a loaded machine cannot make the kill late or starve the valid retry (the wall budget is set far out of reach).
    The earlier version asserted a 6-second wall budget and failed whenever the suite ran under heavy load.
    Asserts the mechanism (stopped, reported at the sandbox stage, retry succeeded), never a duration or the configured number.
    MUTATION: make run_script ignore the child's SIGXCPU exit (code -24) and the stage/reason assertions go red; make the
    retry fail (drop the second reply) and `o.ok` goes red."""
    p = SeqProvider(reply(LOOP), reply(BOX))
    o = await G.generate_part(p, svc, "a block", entry=ENTRY, cpu_s=10, wall_s=600)
    assert o.ok and len(o.attempts) == 1 and len(p.calls) == 2
    assert o.attempts[0].stage == "sandbox" and "processor time" in o.attempts[0].reason


async def test_nothing_is_stored_when_every_attempt_fails(svc):
    o = await G.generate_part(SeqProvider(reply(BROKEN)), svc, "a block", entry=ENTRY, max_attempts=2, **KW)
    assert not o.ok and designs(svc) == 0 and len(o.attempts) == 2 and "ZeroDivisionError" in o.message


async def test_a_reply_that_is_not_json_is_a_failed_attempt_not_an_exception(svc):
    from printerpilot_hub.llm.errors import OutputError

    class Bad(SeqProvider):
        async def complete_json(self, *a, **k):
            self.calls.append(("x", a[1]))
            raise OutputError("The AI did not answer in the expected format.", "")
    o = await G.generate_part(Bad(reply(BOX)), svc, "a block", entry=ENTRY, max_attempts=2, **KW)
    assert not o.ok and [a.stage for a in o.attempts] == ["model", "model"]


async def test_with_no_sandbox_the_model_is_never_even_asked(svc, monkeypatch):
    # "No sandbox" is each platform's own way of being unavailable: no sandbox-exec on a Mac; on Windows the app-sandbox API cannot be
    # loaded. (Pointing SANDBOX_EXEC at nothing, the Mac's way, leaves Windows' sandbox perfectly available, as it should.)
    from printerpilot_hub.cad import winsandbox

    def no_api():
        raise OSError("userenv.dll could not be loaded")
    monkeypatch.setattr(sandbox, "SANDBOX_EXEC", "/nonexistent")
    monkeypatch.setattr(winsandbox, "get_api", no_api)
    p = SeqProvider(reply(BOX))
    o = await G.generate_part(p, svc, "a block", entry=ENTRY, **KW)
    assert not o.ok and p.calls == [] and "not available" in o.message and designs(svc) == 0


# ------------------------------------------------------------------------------------------------ several pieces on purpose
async def test_a_design_that_is_several_pieces_by_design_passes_when_the_count_matches_what_was_built(svc):
    o = await G.generate_part(SeqProvider(reply(TWO, pieces=2)), svc, "two blocks", entry=ENTRY, **KW)
    assert o.ok and "2 pieces" in o.message
    chk = next(c for c in o.revision["checks"] if c["check"] == "one_piece")
    assert chk["status"] == "pass" and "as designed" in chk["sentence"]
    again = svc.get_revision(o.revision["design"], "head", ENTRY)
    assert again["ready"], "the piece count is remembered, or opening it later would call it broken"


@pytest.mark.parametrize("claimed", [1, 3])
async def test_a_wrong_piece_count_fails_the_check_so_a_part_that_came_apart_is_caught(svc, claimed):
    """The claim is CHECKED, not trusted. MUTATION: make `expect_pieces` waive the check (always PASS) in checks.evaluate."""
    o = await G.generate_part(SeqProvider(reply(TWO, pieces=claimed)), svc, "two blocks", entry=ENTRY, max_attempts=1, **KW)
    assert not o.ok and designs(svc) == 0 and "pieces" in o.attempts[0].reason


# ------------------------------------------------------------------------------------------------ what reaches the screen
@pytest.mark.parametrize("summary,request_text,kept", [
    ("A sturdy block.", "a block", True),
    ("A block 40 mm long.", "a block", False),                  # 40 is the model's number, not the customer's
    ("A block 40 mm long.", "a block 40 mm long", True),         # 40 is the customer's
    ("", "a block", False)])
def test_the_models_sentence_is_shown_only_if_every_number_in_it_came_from_the_customer(summary, request_text, kept):
    """MUTATION: make clean_summary return its input unchanged."""
    assert bool(G.clean_summary(summary, request_text)) is kept


@pytest.mark.parametrize("title,request_text,shown", [
    ("Broom hook", "a hook", "Broom hook"),
    ("40 mm broom hook", "a hook", "Generated part"),            # 40 is the model's, about a part it never measured
    ("40 mm broom hook", "a 40 mm hook", "40 mm broom hook"),     # 40 is the customer's
    ("   ", "a hook", "Generated part")])
async def test_a_number_the_model_invented_never_reaches_the_designs_name(svc, title, request_text, shown):
    """The title is the design's name in the Library and the subject of the "Built X: ..." sentence, so the same rule
    as clean_summary applies to it. It falls back to a plain name rather than being dropped, because a design needs
    one. MUTATION: set out.title from doc["title"] directly and "40 mm broom hook" is stored for "a hook"."""
    o = await G.generate_part(SeqProvider(reply(BOX, title=title)), svc, request_text, entry=ENTRY, **KW)
    assert o.ok and o.title == shown and o.revision["name"] == shown
    assert o.message.startswith(f"Built {shown}: ")


async def test_questions_come_back_alongside_the_part_and_never_instead_of_it(svc):
    qs = ["How many stages?", "What ratio?", "Shaft size?", "A fourth question that must be cut"]
    o = await G.generate_part(SeqProvider(reply(BOX, questions=qs)), svc, "a gear train", entry=ENTRY, **KW)
    assert o.ok and o.questions == qs[:3]


async def test_the_answers_to_earlier_questions_reach_the_model(svc):
    p = SeqProvider(reply(BOX))
    await G.generate_part(p, svc, "a gear train", entry=ENTRY, answers="three stages, 4:1", **KW)
    assert "three stages, 4:1" in p.calls[0][1] and "answers to your earlier questions" in p.calls[0][1]


async def test_the_bed_size_is_told_to_the_model(svc):
    p = SeqProvider(reply(BOX))
    await G.generate_part(p, svc, "a block", entry=ENTRY, **KW)
    assert "256 x 256 mm and 256 mm tall" in p.calls[0][1]


# ------------------------------------------------------------------------------------------------ the tool registry
def echo(shown=False):
    async def run(ctx, args):
        return ToolResult(True, "ok " + args["text"], {"x": 1}, shown=shown)
    return run


def tool(name="echo", **kw):
    return Tool(name, kw.pop("summary", "Use it to echo."),
                kw.pop("input_schema", {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}),
                kw.pop("run", echo()), **kw)


CTX = ToolContext(provider=None, cad=None)


def test_a_tool_must_have_a_valid_unique_name_a_schema_and_a_summary():
    r = ToolRegistry()
    r.register(tool())
    for bad in (tool("Echo"), tool("echo"), tool("x", summary=" "), tool("y", input_schema={"type": "array"})):
        with pytest.raises(ToolError):
            r.register(bad)
    assert r.names() == ["echo"]


def test_the_assistant_is_told_each_tools_name_when_to_use_it_and_what_it_takes_and_nothing_else():
    r = ToolRegistry()
    r.register(tool())
    (d,) = r.describe()
    assert set(d) == {"name", "use_when", "arguments"} and d["arguments"]["required"] == ["text"]


async def test_calls_are_checked_before_the_tool_runs():
    r = ToolRegistry()
    r.register(tool())
    assert (await r.call("echo", {"text": "hi"}, CTX)).message == "ok hi"
    for name, args, frag in (("nope", {}, "no tool called"), ("echo", {}, "'text' is required"),
                             ("echo", {"text": 3}, "must be a string"), ("echo", {"text": "a", "z": 1}, "not an argument"),
                             ("echo", "x", "must be an object")):
        res = await r.call(name, args, CTX)
        assert not res.ok and frag in res.message


async def test_a_tool_that_raises_becomes_a_failed_result_and_the_conversation_goes_on():
    async def boom(ctx, args):
        raise RuntimeError("secret detail")
    r = ToolRegistry()
    r.register(tool("boom", run=boom))
    res = await r.call("boom", {"text": "x"}, CTX)
    assert not res.ok and "failed unexpectedly" in res.message and "secret detail" not in res.message


async def test_a_tool_that_may_not_show_things_cannot_mark_its_result_as_shown():
    """MUTATION: delete the `if res.shown and not tool.reaches_screen` line in ToolRegistry.call."""
    r = ToolRegistry()
    r.register(tool("quiet", run=echo(shown=True), reaches_screen=False))
    r.register(tool("loud", run=echo(shown=True), reaches_screen=True))
    assert (await r.call("quiet", {"text": "a"}, CTX)).shown is False
    assert (await r.call("loud", {"text": "a"}, CTX)).shown is True


async def test_the_generate_tool_is_registered_and_shows_only_a_part_that_passed(svc):
    r = ToolRegistry()
    G.register_into(r)
    assert r.names() == ["generate_part"]
    ctx = ToolContext(provider=SeqProvider(reply(BOX)), cad=svc, printer=ENTRY, extra={"sandbox": KW})
    good = await r.call("generate_part", {"request": "a block"}, ctx)
    assert good.ok and good.shown and good.data["revision"]["ready"]
    ctx = ToolContext(provider=SeqProvider(reply(THIN)), cad=svc, printer=ENTRY, extra={"sandbox": KW})
    bad = await r.call("generate_part", {"request": "a plate"}, ctx)
    assert not bad.ok and not bad.shown and bad.data["revision"] is None


TANGENT = ("from build123d import *\nbase = Cylinder(9, 12, align=(Align.CENTER, Align.CENTER, Align.MIN))\n"
           "boss = Pos(-6, 4.5, 11.5) * Cylinder(1.5, 2.0, align=(Align.CENTER, Align.CENTER, Align.MIN))\nresult = base + boss\n")


async def test_a_failed_watertight_check_tells_the_model_where_the_open_edges_are(svc):
    """The real dragon failed three times on '14 open edges' and the model could not see which feature: a boss exactly as far
    out as the body is wide (tangent). The retry now carries the location in the script's own coordinates. MUTATION: make
    `_where` return "" in generate.py."""
    p = SeqProvider(reply(TANGENT), reply(BOX))
    o = await G.generate_part(p, svc, "a disc with a boss", entry=ENTRY, **KW)
    assert o.ok
    second = p.calls[1][1]
    assert "open edges are near these points" in second and "(-7.2, 5.4, 12.0)" in second and "tangent" in second
