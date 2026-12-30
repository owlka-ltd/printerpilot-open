"""Full Claude in the app (printerpilot_hub/chat): the safety property, the grounding rule, and the shapes.

NOTHING HERE REACHES A MODEL OR THE NETWORK. The provider is a scripted fake that returns the dicts a real
one would; the driver is `FakeDriver`, whose `commands_for` is the REAL Moonraker form builder, so the
executor, the safety profile and the per-model allowlist are all genuinely exercised. The one thing that
would need the `claude` CLI is marked and skipped by default at the bottom of this file, with a sentence
saying why.
"""
import asyncio
import json
import time
from pathlib import Path

import pytest
from aiohttp.test_utils import TestClient, TestServer

from printerpilot_hub.audit import AuditLog
from printerpilot_hub.auth import TokenStore
from printerpilot_hub.camera import CameraHub
from printerpilot_hub.chat import facts, printer_tools, runner, thread as thread_mod, tools as chat_tools
from printerpilot_hub.chat.facts import INFERRED, MEASURED, Observer, ground
from printerpilot_hub.chat.runner import ChatService, allowlist_note, build_primer
from printerpilot_hub.chat.thread import Thread, ThreadStore
from printerpilot_hub.chat.tools import ChatTool, ChatToolContext, ChatToolRegistry, ChatToolResult
from printerpilot_hub.credentials import MemoryStore
from printerpilot_hub.drivers.base import PrinterOffline, Unsupported
from printerpilot_hub.executor import Executor
from printerpilot_hub.manager import Manager
from printerpilot_hub.recorder import RecordingStore
from printerpilot_hub.server import Context, build_app

from fakes import FakeDriver, ManagedFake


# ---- scaffolding ----------------------------------------------------------------------------------------
class ScriptedProvider:
    """Returns the next scripted step. Records what it was asked, so a test can assert on the prompt."""

    kind = "fake"

    def __init__(self, steps):
        self.steps = list(steps)
        self.prompts = []

    async def complete_json(self, system, user, schema, *, max_tokens=2048):
        self.prompts.append((system, user))
        if not self.steps:
            raise AssertionError("the loop asked for more steps than the test scripted")
        nxt = self.steps.pop(0)
        return nxt() if callable(nxt) else dict(nxt)


def step(*, note="", calls=(), answer=None, question=None):
    return {"note": note, "tool_calls": [dict(c) for c in calls], "answer": answer, "question": question}


def call(tool, **args):
    return {"tool": tool, "args": args}


class FileDriver(FakeDriver):
    """A FakeDriver that will hand over the file it is printing, so the file-reading tools can be tested."""

    def __init__(self, text: bytes, **kw):
        super().__init__(**kw)
        self._text = text

    async def fetch_job_file(self, dest_dir: Path):
        dest_dir = Path(dest_dir)
        dest_dir.mkdir(parents=True, exist_ok=True)
        p = dest_dir / "job.gcode"
        p.write_bytes(self._text)
        return p


def ctx_for(driver, tmp_path=None, ledger=None):
    mgr = Manager(MemoryStore(), driver_factory=lambda fam: ManagedFake)
    pid = driver.identity["id"]
    mgr.entries[pid] = {**driver.identity, "host": "fake.local"}
    mgr.drivers[pid] = driver
    mgr.connected.add(pid)
    ex = Executor(mgr.get_driver, AuditLog(), kill_switch=lambda: False)
    return ChatToolContext(printers=mgr, executor=ex, ledger=ledger,
                           files=None, observe=Observer().add), ex


async def run_turn(driver, steps, *, tmp_path=None, message="have a look"):
    """One whole turn against a scripted provider. Returns (job, thread, driver)."""
    tctx, _ = ctx_for(driver, tmp_path)
    store = ThreadStore(Path(tmp_path) / "threads") if tmp_path else ThreadStore()
    svc = ChatService(lambda: ChatToolContext(printers=tctx.printers, executor=tctx.executor,
                                              ledger=tctx.ledger, files=tctx.files), store=store)
    t = svc.threads.create()
    job = svc.start(t, message, ScriptedProvider(steps))
    await job.task
    return job, svc.threads.get(t.id), svc


# ---- THE SAFETY PROPERTY, proved rather than asserted in a comment --------------------------------------
async def test_firmware_restart_mid_print_is_carded_not_refused_and_never_reaches_the_printer(tmp_path):
    """Nothing is banned, dangerous things are protected. The model may PROPOSE a firmware restart; it is never sent
    from the conversation. MUTATION: put "FIRMWARE_RESTART" back into a refusal (no proposal) -> the
    `needs_the_customer` assertions fail. MUTATION 2: make the always-confirm branch call the executor ->
    `executor_calls` is no longer empty.
    """
    d = FakeDriver(state="printing")
    job, t, svc = await run_turn(d, [
        step(calls=[call("printer_command", printer_id="sv08-max", action="gcode",
                         args={"line": "FIRMWARE_RESTART"})]),
        step(answer={"text": "Here is a card; nothing has been sent.", "findings": []}),
    ], tmp_path=tmp_path)
    assert d.sent == [], "nothing may reach the printer without the customer's confirm"
    entry = next(x for x in job.steps if x["tool"] == "printer_command")
    prop = entry["needs_the_customer"]
    assert prop["title"] == "Restart the printer's firmware"
    assert "any print in progress stops" in prop["why_risky"].lower()
    assert "FIRMWARE_RESTART" in prop["what_happens"]
    assert "confirm_token" not in json.dumps(prop), "the model must never hold or mint a token"


# THE LITERAL SETS, WRITTEN OUT. They are NOT derived from the module under test, and that is the whole
# point: the first version of the two tests below parametrised over `printer_tools.FORBIDDEN_ACTIONS` and
# `FORBIDDEN_WORDS` themselves, so DELETING a member simply shrank the parameter list and the suite stayed
# green. A reviewer removed `"stop"` and measured it: 100 passed, and `printer_command action=stop` on a
# printing printer came back "Sent", with the cancel reaching the driver. A mid-print cancel with no card,
# through a fully green suite. These literals are the thing that now fails.
EXPECT_CONFIRM_ACTIONS = {"stop", "calibrate", "exclude_object", "home", "jog", "extrude"}
# `start` is not forbidden (nothing banned, dangerous things protected). It is STEERED: never sent raw from `printer_command`,
# turned into a proposal the customer confirms. See test_chat_start_proposal.py.
EXPECT_STEERED_ACTIONS = {"start"}
EXPECT_CONFIRM_WORDS = {"FIRMWARE_RESTART", "RESTART", "M112", "CANCEL_PRINT",
                          "CANCEL_PRINT_CONFIRMED", "M0", "M1", "M81", "M30", "M502", "SAVE_CONFIG",
                          "M999"}


def test_the_never_send_sets_are_exactly_these():
    """MUTATION: remove any member of either set in `printer_tools` -> this names it.

    `stop` and `CANCEL_PRINT_CONFIRMED` are the two that matter most and have the least behind them:
    on an SV08, `stop` maps to `CANCEL_PRINT_CONFIRMED`, which IS a verified unconfirmed entry in the
    printer's safety profile mid-print. The executor would send it without a card. Only this set stops
    it, so it has one layer, not two -- unlike `FIRMWARE_RESTART`, which the executor also always
    confirms.
    """
    assert printer_tools.ALWAYS_CONFIRM_ACTIONS == EXPECT_CONFIRM_ACTIONS
    assert printer_tools.STEERED_ACTIONS == EXPECT_STEERED_ACTIONS
    assert printer_tools.ALWAYS_CONFIRM_WORDS == EXPECT_CONFIRM_WORDS


@pytest.mark.parametrize("line", sorted(EXPECT_CONFIRM_WORDS) + [
    "restart", "  m112 ", "firmware_restart", ";M112", "G1 X1\nM112", "M104 S200\nSAVE_CONFIG",
    "CANCEL_PRINT_CONFIRMED EXTRA=1"])
def test_the_always_confirm_list_is_matched_whatever_the_spelling(line):
    """MUTATION: drop `.upper()` from `confirm_needed` -> the lower-case spellings pass.
    MUTATION 2: stop splitting on newlines -> `"G1 X1\\nM112"` passes."""
    assert printer_tools.confirm_needed("gcode", {"line": line}) is not None, line
    assert printer_tools.forbidden_reason("gcode", {"line": line}) is None, "carded, not refused"


@pytest.mark.parametrize("action", sorted(EXPECT_CONFIRM_ACTIONS))
def test_every_always_confirm_action_has_a_plain_risk(action):
    what, risk = printer_tools.confirm_needed(action, {})
    assert what and risk
    assert printer_tools.forbidden_reason(action, {}) is None, "carded, not refused"


def test_every_always_confirm_word_has_a_plain_risk():
    assert set(printer_tools.WORD_RISK) == EXPECT_CONFIRM_WORDS
    assert set(printer_tools.ACTION_RISK) == EXPECT_CONFIRM_ACTIONS


ARGS_FOR = {"stop": {}, "calibrate": {"kind": "bed_mesh"}, "exclude_object": {"names": ["part_1"]},
            "home": {"axes": "ALL"}, "jog": {"axis": "Z", "distance": 5}, "extrude": {"length": 10}}


@pytest.mark.parametrize("state", ["printing", "paused", "idle"])
@pytest.mark.parametrize("action", sorted(EXPECT_CONFIRM_ACTIONS))
async def test_an_always_confirm_action_is_carded_and_never_runs_without_a_confirm(action, state):
    """THE BEHAVIOUR. Includes IDLE, where the executor would send `home` with no card at all, and `stop`
    on an SV08 mid-print, which its profile pre-approves: only skipping the executor makes this true.

    MUTATION: delete the `confirm_needed` branch from `_printer_command` -> the call reaches the executor and
    the driver (`d.sent` non-empty for idle home/jog, printing stop) and `executor_calls` is non-empty.
    MUTATION 2: pass `confirm_token` in the body -> `executor_calls` is non-empty."""
    d = FakeDriver(state=state)
    tctx, ex = ctx_for(d)
    executor_calls = []
    real = ex.execute

    async def spy(pid, body):
        executor_calls.append(body)
        return await real(pid, body)

    ex.execute = spy
    res = await printer_tools._printer_command(
        tctx, {"printer_id": "sv08-max", "action": action, "args": ARGS_FOR[action]})
    assert res.ok is False
    assert d.sent == [], f"{action} reached the printer with no confirm"
    assert executor_calls == [], "the model's call must not reach the executor"
    assert res.proposal is not None, "it must be offered to the customer as a card"
    assert res.proposal["state"] == state and res.proposal["action"] == action
    assert res.proposal["title"] and res.proposal["what_happens"] and res.proposal["why_risky"]
    assert res.data["needs_confirmation"] is True and res.data["sent"] is False


@pytest.mark.parametrize("line", ["CANCEL_PRINT_CONFIRMED", "M112", "FIRMWARE_RESTART", "SAVE_CONFIG"])
async def test_an_always_confirm_gcode_is_carded_and_never_reaches_a_printing_printer(line):
    """On an SV08 the executor pre-approves `CANCEL_PRINT_CONFIRMED` mid-print, so skipping it is the only
    thing in the way. MUTATION: remove the word from `ALWAYS_CONFIRM_WORDS` -> it reaches the driver."""
    d = FakeDriver(state="printing")
    tctx, _ = ctx_for(d)
    res = await printer_tools._printer_command(
        tctx, {"printer_id": "sv08-max", "action": "gcode", "args": {"line": line}})
    assert res.ok is False and d.sent == [], f"{line} reached the printer"
    assert res.proposal is not None and line in res.proposal["what_happens"]


async def test_a_confirm_token_in_the_models_args_does_not_send_anything():
    """The model must never mint or hold a token. MUTATION: forward `args` as the executor body -> sent."""
    d = FakeDriver(state="printing")
    tctx, _ = ctx_for(d)
    res = await printer_tools._printer_command(
        tctx, {"printer_id": "sv08-max", "action": "gcode",
               "args": {"line": "FIRMWARE_RESTART", "confirm_token": "made-up"}, "confirm_token": "made-up"})
    assert d.sent == [] and res.proposal is not None


async def test_a_malformed_always_confirm_request_is_refused_not_carded():
    """State and argument checks still apply: a jog with no axis is a bad request, not a card."""
    d = FakeDriver(state="idle")
    tctx, _ = ctx_for(d)
    res = await printer_tools._printer_command(
        tctx, {"printer_id": "sv08-max", "action": "jog", "args": {}})
    assert res.ok is False and res.proposal is None and d.sent == []


async def test_a_start_is_still_steered_not_carded():
    assert printer_tools.forbidden_reason("start", {"file": "x.gcode"}) is not None
    assert printer_tools.confirm_needed("start", {}) is None


@pytest.mark.parametrize("state,target,refused", [
    ("printing", 0, True), ("printing", 100, True), ("paused", 0, True),
    ("printing", 245, False),            # hot enough to be a real tuning request: carded, not refused
    ("idle", 0, False), ("idle", 60, False)])
async def test_a_heater_is_not_turned_down_under_a_live_print(state, target, refused):
    """The heater floor had NO test at all: a reviewer replaced its condition with `False` and all 101
    tests still passed. It is also state-dependent, and was not -- turning the bed off on an IDLE
    printer was refused with a message about a running print, which is both over-blocking and untrue.

    MUTATION: delete the `temp` arm of `unsafe_while` -> the three printing/paused rows fail.
    MUTATION 2: drop the `state is None or state in ACTIVE` condition -> the two idle rows fail.
    MUTATION 3: have `_printer_command` call only `forbidden_reason` and not `unsafe_while` -> the three
    printing/paused rows fail, which is what makes the split safe rather than merely tidier.
    """
    d = FakeDriver(state=state)
    tctx, _ = ctx_for(d)
    res = await printer_tools._printer_command(
        tctx, {"printer_id": "sv08-max", "action": "temp",
               "args": {"heater": "extruder", "target": target}})
    if refused:
        assert res.ok is False and res.proposal is None, "a heater-off mid-print is never offered"
        assert "puts the print down" in res.message
        assert d.sent == []
    else:
        assert "puts the print down" not in res.message, res.message
    # The state-independent pass must never be the one deciding this, in either direction: it cannot
    # see the state, so a `temp` refusal from it would be the idle over-block coming back.
    assert printer_tools.forbidden_reason("temp", {"heater": "extruder", "target": target}) is None


def test_an_unknown_state_is_treated_as_a_live_print():
    """Fail-safe direction: a caller that cannot say what the printer is doing must not get the
    permissive branch. The state-dependent rule lives in `unsafe_while`, deliberately separate from the
    never-send list so the latter can run before the printer is touched at all.

    MUTATION: change `state is None or state in ACTIVE` to `state in ACTIVE` -> an unknown state reads
    as not-printing and this fails.
    """
    assert printer_tools.unsafe_while("temp", {"heater": "extruder", "target": 0}, None) is not None
    assert printer_tools.unsafe_while("temp", {"heater": "extruder", "target": 0}, "idle") is None
    # And the never-send list does NOT depend on state, which is why it is the other function.
    assert printer_tools.forbidden_reason("temp", {"heater": "extruder", "target": 0}) is None
    assert printer_tools.confirm_needed("gcode", {"line": "M112"}) is not None


async def test_a_command_off_the_allowlist_comes_back_as_text_not_a_stack_trace(tmp_path):
    """The brief's second required proof. A nozzle target above the 170-300 band is not pre-approved, so the executor answers 428.
    (A working temperature inside the band passes, like speed and flow; outside it still cards.)

    MUTATION: in `_printer_command`, change the `res.status == 428` branch to `raise RuntimeError(...)`
    -> the registry's catch-all turns it into "failed unexpectedly", the message loses the card's words,
    and the `what_happens` assertion fails. Run alone: it fails.
    """
    d = FakeDriver(state="printing")
    job, t, _ = await run_turn(d, [
        step(calls=[call("printer_command", printer_id="sv08-max", action="temp",
                         args={"heater": "extruder", "target": 320})]),
        step(answer={"text": "I cannot change that without your say-so.", "findings": []}),
    ], tmp_path=tmp_path)
    assert d.sent == [], "a carded command must not be sent"
    entry = next(x for x in job.steps if x["tool"] == "printer_command")
    assert entry["state"] == "refused"
    msg = entry["message"]
    assert "Nothing reached the printer" in msg
    assert "confirmation" in msg
    # It came back as something the model can ACT on: a proposal with the card's own plain words.
    prop = entry["needs_the_customer"]
    assert prop["action"] == "temp" and prop["printer_id"] == "sv08-max"
    assert "320" in prop["what_happens"], prop
    assert prop["why_risky"]
    # And it reaches the phone on the answer, so the customer can decide.
    assert job.result["proposals"] == [prop]


async def test_the_model_never_carries_a_confirm_token(tmp_path):
    """It cannot approve its own card. MUTATION: add `"confirm_token": "x"` to the body
    `_printer_command` builds -> this fails on the recorded body."""
    d = FakeDriver(state="printing")
    seen = []
    tctx, ex = ctx_for(d)
    real = ex.execute

    async def spy(pid, body):
        seen.append(dict(body))
        return await real(pid, body)

    ex.execute = spy
    res = await printer_tools._printer_command(
        tctx, {"printer_id": "sv08-max", "action": "temp", "args": {"heater": "extruder", "target": 320}})
    assert res.ok is False
    assert seen and "confirm_token" not in seen[0], seen
    assert seen[0]["expect_state"] == "printing", "the HUB states the state, not the model"


async def test_a_pre_approved_lever_does_go_through_mid_print(tmp_path):
    """Without this the conversation cannot run the worked example at all: raising the speed factor and
    re-measuring is the one lever the allowlist pre-approves. MUTATION: add "speed" to
    `FORBIDDEN_ACTIONS` -> nothing is ever sent and this fails."""
    d = FakeDriver(state="printing")
    job, t, _ = await run_turn(d, [
        step(calls=[call("printer_command", printer_id="sv08-max", action="speed", args={"pct": 140})]),
        step(answer={"text": "Speed is at 140% now.", "findings": []}),
    ], tmp_path=tmp_path)
    assert d.sent == [("speed", {"pct": 140})], d.sent
    entry = next(x for x in job.steps if x["tool"] == "printer_command")
    assert entry["state"] == "done"
    assert "Measure the effect" in entry["message"], "it must not claim the change helped"


async def test_speed_outside_the_safe_band_is_carded_not_sent(tmp_path):
    """The executor's own out-of-range rule, reached through chat. MUTATION: widen the profile's
    speed band -- or let chat pass `confirm_token` -- and 290% would go straight through.

    The band in `safety_profiles.json` is the ONLY thing holding this now. It used to be named alongside
    `HARD_PCT`, the executor's 10-300 window, which was deleted because it refused what the printer can
    do rather than asking about it (nothing banned, just protected). So this is no longer
    belt-and-braces: a card is the whole protection, and a change that stops this carding sends 290% to
    a live print."""
    d = FakeDriver(state="printing")
    tctx, _ = ctx_for(d)
    res = await printer_tools._printer_command(
        tctx, {"printer_id": "sv08-max", "action": "speed", "args": {"pct": 290}})
    assert res.ok is False and d.sent == []
    assert res.proposal is not None


def test_the_safety_table_names_the_write_tool_as_a_write():
    """MUTATION: change the `**WRITE**` cell to `read` -> fails. A table that calls the one write a read
    is the single most misleading thing it could say."""
    doc = printer_tools.__doc__ or ""
    for line in doc.splitlines():
        if line.startswith("| printer_command"):
            assert "**WRITE**" in line, line
            return
    raise AssertionError("the safety table has no row for printer_command")


def test_every_field_a_tool_is_handed_is_actually_read_by_one():
    """THE "WIRED AT ONE END ONLY" SHAPE, caught in this module's own code.

    `eta_history` was declared on `ChatToolContext`, passed in by `server._chat`, and read by NOTHING.
    Three other defects of exactly that shape turned up in this product the same night --
    `firmware_version` whose only writer is a test fixture, `cadReady` declared and never assigned, and
    `Print again` never asking the printer what it holds. A context field that carries nothing is worse
    than an absent one, because the next person wires a feature to it and it reads as supported.

    MUTATION: add a field to `ChatToolContext` that nothing reads -> this fails naming it.
    """
    import dataclasses
    from pathlib import Path
    fields = {f.name for f in dataclasses.fields(ChatToolContext)}
    src = "".join((Path(printer_tools.__file__).parent / n).read_text()
                  for n in ("printer_tools.py", "runner.py", "tuning_tool.py", "attachment_tool.py", "memory_tool.py",
                                                     "start_tool.py", "lineup_tool.py", "cad_tool.py", "sites_tool.py", "slice_tool.py",
                                                     "folder_tool.py", "upload_tool.py"))
    unread = sorted(f for f in fields if f"ctx.{f}" not in src and f".{f}" not in src)
    assert not unread, f"handed to every tool and read by none of them: {unread}"


async def test_a_read_tool_never_touches_the_executor_and_never_raises_a_proposal():
    """`writes=False` is a LABEL shown to the model. This is the behaviour behind it.

    MUTATION: have any read tool call `ctx.executor` -> the exploding stub below raises and that tool's
    row fails. MUTATION 2: have one return a `proposal` -> the second assertion fails.
    """
    class Explodes:
        async def execute(self, *a, **k):
            raise AssertionError("a read tool reached the executor")

    reads = [t for t in printer_tools.TOOLS if not t.writes]
    assert len(reads) == 14, [t.name for t in reads]      # 13 reads + ask_the_customer
    for tool in reads:
        tctx, _ = ctx_for(FakeDriver(state="printing"))
        tctx.executor = Explodes()
        # `seconds: 1` on purpose. The first version passed 999, which `measure_progress` clamped to
        # MAX_WINDOW_S and then really watched a fake printer for 900 seconds -- the suite hung, which
        # is how this was found. One second is under MIN_WINDOW_S, so it refuses at once, and a refusal
        # still proves the two things being asserted.
        res = await tool.run(tctx, {"printer_id": "sv08-max", "pattern": "G4", "path": "/nope",
                                    "question": "q", "why_i_need_it": "w", "budget": "x",
                                    "per_unit": 1, "units": 1, "seconds": 1})
        assert res.proposal is None, f"{tool.name} raised a proposal; only the write tool may"


async def test_every_read_tool_asks_nobody_anything(tmp_path):
    """the card bar section 3b, as a property of the table rather than a promise in prose.

    MUTATION: set `writes=True` on any read tool -> this fails naming it.
    """
    writers = [t.name for t in printer_tools.TOOLS if t.writes]
    assert writers == ["printer_command"], writers


def test_the_safety_table_in_the_header_names_every_tool_and_counts_them_right():
    """That table IS the enumeration of what is exposed, so a tool missing from it is a tool nobody
    decided to expose -- and the opening sentence said "nine reads" when there were thirteen, which a
    reviewer caught by counting. A header that is wrong about its own subject teaches a reader to skip
    the rest of it.

    MUTATION: add a tool to `TOOLS` without a table row, or change the word THIRTEEN -> this fails.
    """
    header = printer_tools.__doc__ or ""
    for t in printer_tools.TOOLS:
        assert f"| {t.name} " in header, f"{t.name} is not in the safety table"
    reads = [t for t in printer_tools.TOOLS
             if not t.writes and t.name != printer_tools.ASK_TOOL]
    assert len(reads) == 13, f"{len(reads)} read tools; the header says THIRTEEN"
    assert "THIRTEEN reads" in header
    assert len([t for t in printer_tools.TOOLS if t.writes]) == 1


def test_the_primer_tells_the_model_what_it_may_never_ask_for():
    """A model that learns the limits by being refused wastes a step and then says "computer says no".

    MUTATION: delete the `always_needs_the_customers_yes` key from `allowlist_note` -> fails.
    """
    note = allowlist_note("printing")
    assert set(printer_tools.ALWAYS_CONFIRM_ACTIONS) == set(note["always_needs_the_customers_yes"])
    assert "FIRMWARE_RESTART" in note["gcode_words_that_always_need_the_customers_yes"]
    assert note["pre_approved_while_printing_or_paused"] == ["speed", "flow", "fan", "light", "pause",
                                                             "resume"]
    assert set(printer_tools.ALWAYS_CONFIRM_ACTIONS) <= set(note["actions_i_may_attempt"]), "proposable"


def test_the_primers_allowlist_cannot_drift_from_the_executors(monkeypatch):
    """It is derived from `executor.ACTIONS`, not re-listed.

    MUTATION: hardcode any list in `allowlist_note` -> the action added below stops appearing and this
    fails. The first version of this test compared the derived list against `ACTIONS` and nothing else,
    which a hardcoded list that HAPPENED to be correct today survived -- a test that passed with the
    change reverted, so it pinned nothing. Adding an action is what makes drift observable.
    """
    from printerpilot_hub import executor
    from printerpilot_hub.chat import runner as r
    monkeypatch.setattr(r, "ACTIONS", (*executor.ACTIONS, "levitate"))
    offered = set(allowlist_note(None)["actions_i_may_attempt"])
    assert "levitate" in offered, "the primer is not reading the executor's own list"
    assert offered == ((set(executor.ACTIONS) | {"levitate"}) - printer_tools.STEERED_ACTIONS)


# ---- MEASURED versus INFERRED -------------------------------------------------------------------------
def test_a_measurement_the_model_invented_is_demoted():
    """MUTATION: in `ground`, return `Finding(claim, MEASURED, refs)` whenever `wants_measured` -> a
    citation-free claim keeps the badge and this fails."""
    obs = Observer()
    o = obs.add("nozzle temperature", 229.5, "read once")
    out = ground([{"claim": "the nozzle held 229.5", "basis": "measured", "from": [o.ref]},
                  {"claim": "the bed is fine", "basis": "measured", "from": []},
                  {"claim": "it is probably the infill", "basis": "measured", "from": ["o99"]}],
                 obs.refs())
    assert [f.basis for f in out] == [MEASURED, INFERRED, INFERRED]
    assert out[1].note == facts.DEMOTED_NO_SOURCE
    assert out[2].note == facts.DEMOTED_UNKNOWN_REF


def test_a_finish_time_claim_with_no_measured_window_is_demoted():
    """The six-ETAs rule. MUTATION: delete the `is_rate_claim(...) and not any(o.window_s ...)` branch
    in `ground` -> a finish time backed by one instant read passes as measured, which is exactly what
    went wrong."""
    obs = Observer()
    instant = obs.add("progress", 71.2, "read once", source="byte_position")      # no window
    watched = obs.add("achieved rate", 9.94, "watched for 240 s", window_s=240.0,
                      source="measured_here")
    bad = ground([{"claim": "it will finish by 06:06", "basis": "measured", "from": [instant.ref]}],
                 obs.refs())
    good = ground([{"claim": "it will finish by 08:10", "basis": "measured", "from": [watched.ref]}],
                  obs.refs())
    assert bad[0].basis == INFERRED and bad[0].note == facts.DEMOTED_NO_WINDOW
    assert good[0].basis == MEASURED


@pytest.mark.parametrize("claim,is_rate", [
    ("it will finish by 08:10", True), ("the rate is 9.94 %/h", True),
    ("it is going faster now", True), ("it will make the deadline", True),
    ("two hours remaining", True),
    # ADDED after a reviewer measured that the regex was NOT loose, despite its comment saying so.
    # Every one of these came back False, so an instant read could back it as measured -- and each is
    # the six-wrong-ETAs claim in different words.
    ("done in about 3 hours", True), ("ready by morning", True), ("complete around 6am", True),
    ("needs 4 more hours", True), ("about 40 minutes left", True), ("it'll be done overnight", True),
    ("it should be off the bed by 8 o'clock", True),
    # AND THE OTHER DIRECTION, which the first fix broke. Adding a bare `done` made "about 40% done" a
    # finish-time claim: a plain progress statement, honestly backed by an instrument with a known
    # error, demoted to a guess. An assistant that will not stand behind its own measurements is no
    # more use than one that overstates them, so these must all stay False.
    ("about 40% done", False), ("it is done", False), ("the plate is complete", False),
    ("71.2% done, read just now", False), ("ready to start", False),
    ("square_corner_velocity is 5", False), ("the nozzle is at 230", False),
    ("there are 41 objects", False), ("the bed is not level", False),
    ("the slicer re-asserts acceleration 570 times", False),
    ("a 2 MB window held 5 layer changes", False)])
def test_which_claims_are_rate_claims(claim, is_rate):
    assert facts.is_rate_claim(claim) is is_rate


def test_a_short_watched_window_cannot_back_a_finish_time():
    """The grounding hole a reviewer found: `_measure_progress` breaks out of its loop on a driver error
    mid-window and stamps whatever it managed -- so a 12-second window could arrive looking measured
    and back a finish time. A stamp is not enough; the window has to be long enough to mean something.

    MUTATION: drop the `max(windows) < MIN_CREDIBLE_WINDOW_S` branch in `ground` -> the 12 s row is
    published as measured, which is exactly the two-minute sample that said 06:06.
    """
    obs = Observer()
    short = obs.add("rate", 9.9, "watched for 12 s", window_s=12.0, source="measured_here")
    long = obs.add("rate", 9.9, "watched for 240 s", window_s=240.0, source="measured_here")
    bad = ground([{"claim": "it will finish at 06:06", "basis": "measured", "from": [short.ref]}],
                 obs.refs())
    good = ground([{"claim": "it will finish at 08:10", "basis": "measured", "from": [long.ref]}],
                  obs.refs())
    assert bad[0].basis == INFERRED and "less than 120 seconds" in bad[0].note
    assert good[0].basis == MEASURED
    # A non-rate claim is untouched by the window rule: a short read is a fine basis for "it is printing".
    assert ground([{"claim": "it is printing", "basis": "measured", "from": [short.ref]}],
                  obs.refs())[0].basis == MEASURED


def test_the_two_window_floors_cannot_drift_apart():
    """`facts` restates the floor rather than importing it (it is the leaf module). Restating a constant
    is how two copies drift, so the drift is what is pinned.

    MUTATION: change either constant -> this fails.
    """
    assert facts.MIN_CREDIBLE_WINDOW_S == printer_tools.MIN_WINDOW_S


async def test_a_window_cut_short_by_a_dead_printer_is_a_refusal_not_a_rate(monkeypatch):
    """MUTATION: delete the achieved-window check in `_measure_progress` -> a rate is reported from the
    few seconds it managed before the printer stopped answering."""
    monkeypatch.setattr(printer_tools, "SAMPLE_GAP_S", 0.01)
    monkeypatch.setattr(printer_tools, "MIN_WINDOW_S", 5.0)
    pcts = iter([0.70, 0.71])

    class DiesMidWindow(FakeDriver):
        async def status(self):
            nxt = next(pcts, None)
            if nxt is None:
                raise PrinterOffline("no route to host", "Check it is on.")
            p = await super().status()
            p["job"] = {"file": "p.gcode", "progress": nxt, "layer": 1, "total_layers": 10,
                        "started_at": 0, "eta_at": None, "eta_confidence": 0.5, "thumbnail_url": None,
                        "plastic_g": None, "tools_used": []}
            return p

    tctx, _ = ctx_for(DiesMidWindow(state="printing"))
    res = await printer_tools._measure_progress(tctx, {"printer_id": "sv08-max", "seconds": 5.0})
    assert res.ok is False, res.data
    assert "too short to turn into a rate" in res.message
    assert res.observations == [], "nothing may be stamped as measured"


async def test_an_answers_grounding_is_checked_end_to_end(tmp_path):
    """The whole path: a tool measures, the model cites it for one claim and invents another.

    MUTATION: in `_answer`, pass `ans.get("findings")` straight through instead of through `ground` ->
    the invented claim keeps its "measured" badge and this fails.
    """
    d = FakeDriver(state="printing")
    job, t, _ = await run_turn(d, [
        step(calls=[call("read_printer_state", printer_id="sv08-max")]),
        step(answer={"text": "Here is what I found.", "findings": [
            {"claim": "it is printing", "basis": "measured", "from": ["o1"]},
            {"claim": "it will finish at 06:06", "basis": "measured", "from": ["o1"]},
            {"claim": "the corner velocity is the limit", "basis": "measured", "from": []}]}),
    ], tmp_path=tmp_path)
    got = {f["claim"]: f["basis"] for f in job.result["findings"]}
    assert got["it is printing"] == MEASURED
    assert got["it will finish at 06:06"] == INFERRED, "an instant read cannot back a finish time"
    assert got["the corner velocity is the limit"] == INFERRED
    assert job.result["measured"], "the measurements are returned so the customer can check them"


async def test_a_measurement_from_an_earlier_turn_is_still_citable(tmp_path):
    """Each step of the worked example corrects the one before, so turn three must be able to cite
    turn one. MUTATION: in `_answer`, use `obs.refs()` alone instead of merging `thread.known_refs()`
    -> an earlier turn's ref is unknown and gets demoted."""
    d = FakeDriver(state="printing")
    tctx, _ = ctx_for(d)
    store = ThreadStore(tmp_path / "threads")
    svc = ChatService(lambda: ChatToolContext(printers=tctx.printers, executor=tctx.executor),
                      store=store)
    t = svc.threads.create()
    j1 = svc.start(t, "what is it doing", ScriptedProvider([
        step(calls=[call("read_printer_state", printer_id="sv08-max")]),
        step(answer={"text": "printing", "findings": []})]))
    await j1.task
    t2 = svc.threads.get(t.id)
    assert t2.observation_count() == 1
    j2 = svc.start(t2, "and now?", ScriptedProvider([
        step(answer={"text": "same as before", "findings": [
            {"claim": "it was printing when I looked", "basis": "measured", "from": ["o1"]}]})]))
    await j2.task
    assert j2.result["findings"][0]["basis"] == MEASURED, j2.result["findings"]


# ---- CONSERVATION LAWS: falsifying an answer, not only reasoning towards one ----------------------------
# Written from the night's worst failure: six finish times for one print, then two more corrections, the
# last of which reversed the central claim. Layer 84 cost 1.71% of the file and layer 85 cost 1.80% against
# a 6.6-minute average -- a six-fold spread over forty identical parts. What settled it was arithmetic:
# 29 layers at 1.8% needs 52% of the file and only 25% remained, so the layer-based answers were IMPOSSIBLE
# rather than merely optimistic.
def test_a_claim_that_spends_more_than_remains_is_marked_impossible():
    """MUTATION: make `exceeds` return None unconditionally -> the impossible claim is published as
    measured, which is exactly what happened on the night. Run alone: it fails."""
    b = {printer_tools.FILE_REMAINING: facts.Budget(printer_tools.FILE_REMAINING, 25.4, "% of the file",
                                                    "sv08-max reported 74.6% done", 0.0)}
    obs = Observer()
    o = obs.add("per-layer cost", 1.8, "measured over two layers")
    out = ground([{"claim": "29 layers remain at 1.8% each, so it finishes at 11:40", "basis": "measured",
                   "from": [o.ref], "implies": {"budget": printer_tools.FILE_REMAINING, "amount": 52.2}}],
                 obs.refs(), b)
    assert out[0].basis == facts.IMPOSSIBLE
    assert "cannot be right" in out[0].note
    assert "52.2 % of the file" in out[0].note and "25.4 % of the file" in out[0].note


def test_impossible_outranks_measured_and_outranks_the_window_rule():
    """An impossible claim does not become truer for being measured, and must not be softened to
    `inferred` either -- `inferred` reads as "a view", and this is not a view, it is refuted.

    MUTATION: move the `exceeds` check BELOW the basis branches in `ground` -> a rate-shaped impossible
    claim is demoted to `inferred` first and never reaches the budget check, so this fails.
    """
    b = {"f": facts.Budget("f", 10.0, "% of the file", "read just now", 0.0)}
    obs = Observer()
    watched = obs.add("rate", 9.9, "watched for 240 s", window_s=240.0)
    out = ground([{"claim": "it will finish at 06:06", "basis": "measured", "from": [watched.ref],
                   "implies": {"budget": "f", "amount": 52.0}}], obs.refs(), b)
    assert out[0].basis == facts.IMPOSSIBLE, out[0].to_dict()


@pytest.mark.parametrize("implies", [
    None, {}, "nonsense", {"budget": "f"}, {"amount": 99},
    {"budget": "unknown_budget", "amount": 999},
    {"budget": "f", "amount": "lots"}, {"budget": "f", "amount": True},
    {"budget": "f", "amount": float("nan")}, {"budget": "f", "amount": 10.0}])
def test_an_unstated_or_uncheckable_implication_refutes_nothing(implies):
    """No false positives, by construction. An over-eager impossibility claim is the same disease in a
    new coat, so silence here must mean "not checked", never "refuted".

    MUTATION: make `exceeds` return a sentence when it cannot parse the implication -> several of these
    fail, and the assistant starts calling correct answers impossible.
    """
    b = {"f": facts.Budget("f", 10.0, "% of the file", "read just now", 0.0)}
    assert facts.exceeds(implies, b) is None


async def test_the_hub_does_the_arithmetic_and_refuses_the_impossible_answer():
    """The tool the model calls BEFORE answering. The hub computes it, so the model cannot fudge it.

    MUTATION: in `_test_against_a_budget`, compute `needed = per` instead of `per * units` -> 29 layers
    at 1.8% reads as 1.8% and the impossible answer is waved through.
    """
    class AtSeventyFive(FakeDriver):
        async def status(self):
            p = await super().status()
            p["job"] = {"file": "plate.gcode", "progress": 0.746, "layer": 85, "total_layers": 115,
                        "started_at": 0, "eta_at": None, "eta_confidence": 0.5, "thumbnail_url": None,
                        "plastic_g": None, "tools_used": []}
            return p

    tctx, _ = ctx_for(AtSeventyFive(state="printing"))
    bad = await printer_tools._test_against_a_budget(
        tctx, {"printer_id": "sv08-max", "budget": printer_tools.FILE_REMAINING,
               "per_unit": 1.8, "units": 29})
    assert bad.ok is False
    assert bad.data["possible"] is False
    assert bad.data["needed"] == pytest.approx(52.2)
    assert "29 x 1.8 = 52.2" in bad.data["working"]
    assert "Do not give that answer" in bad.message

    ok = await printer_tools._test_against_a_budget(
        tctx, {"printer_id": "sv08-max", "budget": printer_tools.FILE_REMAINING,
               "per_unit": 0.8, "units": 29})
    assert ok.ok and ok.data["possible"] is True
    assert "not the same as being right" in ok.message, "fitting a budget is not a proof"


def _printing_at(pct, state="printing"):
    """A FakeDriver reporting a real job. Needed because the plain fake reports `job: None`, which is
    why the first version of the test below passed with the state check deleted -- the progress check
    was answering for it. Measured by a reviewer."""
    class WithJob(FakeDriver):
        async def status(self):
            p = await super().status()
            p["job"] = {"file": "plate.gcode", "progress": pct, "layer": 85, "total_layers": 115,
                        "started_at": 0, "eta_at": None, "eta_confidence": 0.5, "thumbnail_url": None,
                        "plastic_g": None, "tools_used": []}
            return p
    return WithJob(state=state)


async def test_a_budget_that_cannot_be_measured_is_said_so_not_assumed():
    """MUTATION: have `measure_budgets` fall back to a default remaining figure -> an untested answer is
    returned as tested, which is worse than not checking at all."""
    tctx, _ = ctx_for(FakeDriver(state="idle"))          # no job at all
    assert await printer_tools.measure_budgets(tctx, "sv08-max") == {}
    res = await printer_tools._test_against_a_budget(
        tctx, {"printer_id": "sv08-max", "budget": printer_tools.FILE_REMAINING, "per_unit": 1.0,
               "units": 5})
    assert res.ok is False
    assert "cannot measure what is left" in res.message and "untested" in res.message


@pytest.mark.parametrize("state", ["idle", "complete", "cancelled", "error"])
async def test_there_is_no_file_budget_on_a_printer_that_is_not_printing(state):
    """A finished print reports progress 1.0, and a cancelled one reports whatever it stopped at. Either
    would mint a `file_remaining_pct` that means nothing.

    MUTATION: delete the `state not in ACTIVE` check in `measure_budgets` -> every row here produces a
    budget. The first version of the test above did NOT catch that mutation, because its idle fake
    reported no `job` at all, so the progress check answered instead. A reviewer measured that: 101
    passed with the state check gone.
    """
    tctx, _ = ctx_for(_printing_at(1.0, state=state))
    assert await printer_tools.measure_budgets(tctx, "sv08-max") == {}, state


async def test_two_printers_running_means_no_automatic_budget():
    """`file_remaining_pct` has no printer in its name, so with two machines printing the answer-time
    reading could come from the OTHER one and refute a correct claim. The primer therefore offers no
    budget and the model must use the printer-scoped tool.

    MUTATION: drop the `len(running) == 1` condition in `build_primer` -> a budget appears here, taken
    from whichever printer happened to be first.
    """
    a, b = _printing_at(0.20), _printing_at(0.90)
    b.identity["id"] = "u1"
    mgr = Manager(MemoryStore(), driver_factory=lambda fam: ManagedFake)
    for d in (a, b):
        pid = d.identity["id"]
        mgr.entries[pid] = {**d.identity, "host": "fake.local"}
        mgr.drivers[pid] = d
        mgr.connected.add(pid)
    ctx = ChatToolContext(printers=mgr, executor=None, observe=Observer().add)
    out = await build_primer(ctx)
    assert len(out["printers"]) == 2
    assert out["budgets_you_cannot_exceed"] == {}, "an ambiguous budget must not be offered"
    # But the tool still answers, because the model names the printer.
    one = await printer_tools.measure_budgets(ctx, "sv08-max")
    assert one[printer_tools.FILE_REMAINING].remaining == pytest.approx(80.0)


def test_the_roomier_of_the_two_readings_is_the_one_used():
    """THE DIRECTION IS DELIBERATE AND IT IS THE OPPOSITE OF WHAT I FIRST BUILT.

    A reviewer found the failure: the model reasons from the figure the primer GAVE it, says "the
    remaining 25%", the print advances to 24% during a long `measure_progress`, and a correct answer is
    published as IMPOSSIBLE. Calling a right answer impossible is the worst thing this check can do --
    it is the same confident wrongness it exists to prevent, pointed the other way. So the budget is the
    roomier of the two readings, and this check can only ever refute LESS.

    MUTATION: use `fresh` alone, or take the smaller -> the 25.0 row below becomes IMPOSSIBLE.
    """
    primer = {printer_tools.FILE_REMAINING: {"name": printer_tools.FILE_REMAINING, "remaining": 25.4,
                                             "unit": "% of the file", "how": "read at the start",
                                             "at": 1.0}}
    fresh = {printer_tools.FILE_REMAINING: facts.Budget(printer_tools.FILE_REMAINING, 24.0,
                                                        "% of the file", "read just now", 2.0)}
    merged = runner._roomier(primer, fresh)
    assert merged[printer_tools.FILE_REMAINING].remaining == pytest.approx(25.4)
    assert facts.exceeds({"budget": printer_tools.FILE_REMAINING, "amount": 25.0}, merged) is None
    # And it still refutes what is genuinely impossible against the roomier figure.
    assert facts.exceeds({"budget": printer_tools.FILE_REMAINING, "amount": 52.2}, merged) is not None


def test_a_primer_row_that_will_not_rebuild_is_dropped_not_guessed():
    """A malformed primer row must vanish, not become a Budget with made-up numbers.

    THE FIRST VERSION OF THIS TEST PINNED NOTHING and a revert-check caught it: it only checked the
    merge WITH a good `fresh` row present, and `_roomier` keeps the roomier of the two, so a fabricated
    row of 0.0 was masked by the real 10.0 and the mutation survived. The case that matters is the one
    where there is nothing to mask it.

    MUTATION: build a Budget with defaults when a key is missing or unparseable -> the junk row appears
    in the merge below and this fails naming it.
    """
    junk_rows = ({"f": "not a dict"}, {"f": {}}, {"f": {"remaining": "lots", "unit": "u", "how": "h"}},
                 {"f": {"remaining": None, "unit": "u", "how": "h"}})
    for junk in junk_rows:
        # NO fresh row, so only `_roomier` can put anything in the result.
        assert runner._roomier(junk, {}) == {}, junk
        # And a junk row cannot displace or outrank a real one either.
        fresh = {"f": facts.Budget("f", 10.0, "% of the file", "read just now", 2.0)}
        assert runner._roomier(junk, fresh)["f"].remaining == 10.0, junk
    # A WELL-FORMED primer row is kept, so the test above is not passing by rejecting everything.
    good = {"f": {"name": "f", "remaining": 25.4, "unit": "% of the file", "how": "read earlier",
                  "at": 1.0}}
    assert runner._roomier(good, {})["f"].remaining == pytest.approx(25.4)


async def test_a_correct_claim_is_not_refuted_because_the_print_advanced_mid_turn(tmp_path):
    """The reviewer's scenario, end to end through a real turn: the model is told 25% remains, spends
    the turn measuring, and answers "the remaining 25%" while the print has moved on to 24%.

    MUTATION: in `_answer_now`, pass `fresh` instead of `_roomier(...)` -> this finding comes back
    IMPOSSIBLE and the assistant contradicts an answer that was right.
    """
    pcts = iter([0.746, 0.746, 0.76])          # primer, a tool read, then answer time

    class Advancing(FakeDriver):
        async def status(self):
            p = await super().status()
            p["job"] = {"file": "plate.gcode", "progress": next(pcts, 0.76), "layer": 85,
                        "total_layers": 115, "started_at": 0, "eta_at": None, "eta_confidence": 0.5,
                        "thumbnail_url": None, "plastic_g": None, "tools_used": []}
            return p

    job, t, _ = await run_turn(Advancing(state="printing"), [
        step(calls=[call("read_printer_state", printer_id="sv08-max")]),
        step(answer={"text": "about a quarter to go", "findings": [
            {"claim": "the remaining 25.4% is about 14 layers", "basis": "inferred", "from": [],
             "implies": {"budget": printer_tools.FILE_REMAINING, "amount": 25.4}}]}),
    ], tmp_path=tmp_path)
    f = job.result["findings"][0]
    assert f["basis"] == facts.INFERRED, f
    assert "cannot be right" not in f.get("note", ""), f


async def test_a_budget_that_only_exists_at_answer_time_still_refutes(tmp_path):
    """What the re-measure is actually FOR, now that the roomier reading wins: a print that was not
    running when the turn began has no primer budget, and must still be checked against.

    MUTATION: delete the `measure_budgets` call from `_answer_now` -> there is no budget at all and the
    impossible claim is published.
    """
    states = iter(["idle", "printing", "printing", "printing"])

    class Starts(FakeDriver):
        async def status(self):
            self.state = next(states, "printing")
            p = await super().status()
            p["job"] = None if p["state"] != "printing" else {
                "file": "plate.gcode", "progress": 0.90, "layer": 100, "total_layers": 115,
                "started_at": 0, "eta_at": None, "eta_confidence": 0.5, "thumbnail_url": None,
                "plastic_g": None, "tools_used": []}
            return p

    d = Starts(state="idle")
    job, t, _ = await run_turn(d, [
        step(answer={"text": "loads left", "findings": [
            {"claim": "50% of the file is still to go", "basis": "inferred", "from": [],
             "implies": {"budget": printer_tools.FILE_REMAINING, "amount": 50.0}}]}),
    ], tmp_path=tmp_path)
    f = job.result["findings"][0]
    assert f["basis"] == facts.IMPOSSIBLE, f
    assert job.result["budgets"], "the budgets are returned so the customer can see what refuted it"


async def test_an_implication_the_hub_could_not_check_says_so(tmp_path):
    """Fail-open is right here, but a SILENT fail-open is not: "checked and fine" and "I had no budget
    to check against" must not look identical on the phone.

    MUTATION: delete the `unchecked` note in `ground` -> the finding comes back with no note and the
    customer cannot tell an unverified claim from a verified one.
    """
    job, t, _ = await run_turn(FakeDriver(state="idle"), [
        step(answer={"text": "about four hours", "findings": [
            {"claim": "29 layers at 1.8% each", "basis": "inferred", "from": [],
             "implies": {"budget": printer_tools.FILE_REMAINING, "amount": 52.2}}]}),
    ], tmp_path=tmp_path)
    f = job.result["findings"][0]
    assert f["basis"] == facts.INFERRED
    assert facts.UNCHECKED_BUDGET in f["note"], f


async def test_the_primer_tells_the_model_which_quantities_it_cannot_exceed():
    """MUTATION: delete the `budgets_you_cannot_exceed` key from `build_primer` -> the model does not
    know a conservation law exists and never calls the tool that would refute it."""
    class Printing(FakeDriver):
        async def status(self):
            p = await super().status()
            p["job"] = {"file": "plate.gcode", "progress": 0.746, "layer": 85, "total_layers": 115,
                        "started_at": 0, "eta_at": None, "eta_confidence": 0.5, "thumbnail_url": None,
                        "plastic_g": None, "tools_used": []}
            return p

    tctx, _ = ctx_for(Printing(state="printing"))
    out = await build_primer(tctx)
    b = out["budgets_you_cannot_exceed"][printer_tools.FILE_REMAINING]
    assert b["remaining"] == pytest.approx(25.4, abs=0.05)
    assert b["unit"] == "% of the file" and "read just now" in b["how"]
    assert "impossible" in out["how_budgets_work"]


# ---- NAME THE INSTRUMENT, NOT JUST THE NUMBER -----------------------------------------------------------
# From the 229-instant measurement: the conclusion that the hub's progress source was WORSE than byte position was
# one sentence from reaching the user, and was backwards. The slicer's own remaining-minutes is 0.27% median, the
# hub's M73 time-percent 1.35%, byte position 1.92%, layer rate 9.30%. Two POSITION measures agreeing says nothing
# about which tracks TIME.
def test_a_finish_time_claim_that_names_no_instrument_is_demoted():
    """MUTATION: delete the `not any(o.source for o in cited)` arm in `ground` -> a finish time backed
    by a long window but no named instrument publishes as measured, unauditable."""
    obs = Observer()
    nameless = obs.add("progress rate", 9.9, "watched for 600 s", window_s=600.0)
    named = obs.add("progress rate", 9.9, "watched for 600 s", window_s=600.0, source="measured_here")
    bad = ground([{"claim": "it will finish at 09:40", "basis": "measured", "from": [nameless.ref]}],
                 obs.refs())
    good = ground([{"claim": "it will finish at 09:40", "basis": "measured", "from": [named.ref]}],
                  obs.refs())
    assert bad[0].basis == INFERRED and bad[0].note == facts.DEMOTED_NO_INSTRUMENT
    assert good[0].basis == MEASURED


def test_a_non_rate_claim_does_not_need_an_instrument():
    """The rule is scoped, and the scoping is the point: holding "there are 41 objects" to an
    instrument-error standard would be the over-eager version of this discipline.

    MUTATION: drop `is_rate_claim(claim)` from the new arm -> this fails.
    """
    obs = Observer()
    o = obs.add("objects in the file", 41, "counted in a 2 MB sample")
    out = ground([{"claim": "the plate holds 41 objects", "basis": "measured", "from": [o.ref]}],
                 obs.refs())
    assert out[0].basis == MEASURED, out[0].to_dict()


def test_a_measurement_carries_its_error_and_cannot_be_quoted_without_it():
    """MUTATION: drop the SOURCES lookup from `Observation.to_dict` -> the row carries a figure with
    nothing about how wrong it can be, which is the sentence that cannot be checked."""
    o = Observer().add("progress", 71.2, "read once", source="slicer_time_percent")
    d = o.to_dict()
    assert d["source"] == "slicer_time_percent"
    assert d["typical_error_pct"] == 1.35 and d["worst_error_pct"] == 3.24
    assert d["error_measured_over_n_instants"] == facts.SOURCE_SAMPLE_N == 229
    assert "byte position" in d["source_caveat"], "the M73/byte-position ambiguity must be stated"


def test_the_source_table_keeps_the_measured_ordering():
    """The table IS the measurement, and getting its ORDER wrong is the mistake that was nearly relayed to the
    user: the slicer's own estimate beats byte position, and layer rate is far worse than both. MUTATION: swap
    any two error figures -> this fails.
    """
    s = facts.SOURCES
    assert s["slicer_remaining_minutes"].median_error_pct < s["slicer_time_percent"].median_error_pct
    assert s["slicer_time_percent"].median_error_pct < s["byte_position"].median_error_pct
    assert s["byte_position"].median_error_pct < s["layer_rate"].median_error_pct
    assert s["layer_rate"].median_error_pct > 5.0, "layer rate is the worst of the four, by a lot"
    assert "six-fold spread" in s["layer_rate"].caveat


def test_an_unknown_source_is_called_unverified_rather_than_silently_errorless():
    """MUTATION: drop the `elif self.source` arm -> a source the table does not know produces a row
    with no error field at all, which reads as "no error" rather than "not measured"."""
    d = Observer().add("something", 1, "read once", source="a_source_nobody_measured").to_dict()
    assert d["source"] == "a_source_nobody_measured"
    assert d["typical_error_pct"] is None
    assert "unverified" in d["source_caveat"]


def test_a_published_finding_says_what_it_came_from_in_words():
    """What the phone puts after the number. MUTATION: have `says_source` read an error figure off the
    finding instead of the SOURCES table -> a model could publish a flattering error it made up."""
    obs = Observer()
    o = obs.add("progress", 40.0, "read once", source="slicer_remaining_minutes")
    out = ground([{"claim": "about 40% done", "basis": "measured", "from": [o.ref]}], obs.refs())
    d = out[0].to_dict()
    assert d["sources"] == ["slicer_remaining_minutes"]
    assert "the slicer's own remaining-time figure" in d["from_what"]
    assert "within 0.27%" in d["from_what"] and "229 readings" in d["from_what"]


async def test_the_state_read_names_its_progress_instrument_and_its_ambiguity():
    """The observability gap, surfaced rather than papered over: with no M73 in the file Klipper puts
    the byte position in the same field and nothing tells them apart.

    MUTATION: delete `progress_source_caveat` from `_state_facts` -> the hub reports a 1.35% figure
    for a field that may be the 1.92% one, which is claiming the better of two instruments.
    """
    class Printing(FakeDriver):
        async def status(self):
            p = await super().status()
            p["job"] = {"file": "p.gcode", "progress": 0.712, "layer": 83, "total_layers": 115,
                        "started_at": 0, "eta_at": None, "eta_confidence": 0.5, "thumbnail_url": None,
                        "plastic_g": None, "tools_used": [],
                        "eta_basis": "observed_pace", "eta_sources": ["m73", "pace"]}
            return p

    tctx, _ = ctx_for(Printing(state="printing"))
    res = await printer_tools._read_printer_state(tctx, {"printer_id": "sv08-max"})
    st = res.data["status"]
    assert st["progress_pct"] == 71.2
    assert "M73" in st["progress_source"]
    assert st["progress_typical_error_pct"] == 1.35
    assert "byte position" in st["progress_source_caveat"]
    # And the driver's own account of its ETA is passed through, not summarised away.
    assert st["eta_basis"] == "observed_pace" and st["eta_sources"] == ["m73", "pace"]


async def test_a_driver_that_does_not_explain_its_eta_gets_no_invented_explanation():
    """MUTATION: default `eta_basis` to a string in `_state_facts` -> a Bambu, which reports neither,
    is given an explanation of an ETA nobody can account for."""
    tctx, _ = ctx_for(FakeDriver(state="printing"))
    st = (await printer_tools._read_printer_state(tctx, {"printer_id": "sv08-max"})).data["status"]
    assert "eta_basis" not in st and "eta_sources" not in st


async def test_a_watched_rate_states_the_instrument_it_was_watched_through(monkeypatch):
    """A rate measured here is still read THROUGH an instrument, and that instrument's error is the
    floor under it. MUTATION: drop `source="measured_here"` -> every finish time built on it is
    demoted for naming no instrument, which would be the hub blaming the model for its own omission.
    MUTATION 2: drop `read_through` from the data -> the figure arrives with no floor under it.
    """
    monkeypatch.setattr(printer_tools, "MIN_WINDOW_S", 0.2)
    monkeypatch.setattr(printer_tools, "MIN_RATE_WINDOW_S", 0.05)
    monkeypatch.setattr(printer_tools, "SAMPLE_GAP_S", 0.05)
    pcts = iter([0.70, 0.71, 0.72, 0.72, 0.72])

    class Moving(FakeDriver):
        async def status(self):
            p = await super().status()
            p["job"] = {"file": "p.gcode", "progress": next(pcts, 0.72), "layer": 83,
                        "total_layers": 115, "started_at": 0, "eta_at": None, "eta_confidence": 0.5,
                        "thumbnail_url": None, "plastic_g": None, "tools_used": []}
            return p

    tctx, _ = ctx_for(Moving(state="printing"))
    res = await printer_tools._measure_progress(tctx, {"printer_id": "sv08-max", "seconds": 0.3})
    assert res.ok, res.message
    assert res.observations[0].source == "measured_here"
    assert "M73" in res.data["read_through"]
    assert res.data["read_through_typical_error_pct"] == 1.35
    assert "byte position" in res.data["read_through_caveat"]


def test_the_model_is_told_to_name_the_instrument():
    """The prompt half. It is not the enforcement -- `ground` is -- but a model that is never asked
    will never do it, and then every rate claim is demoted and the feature is useless.

    MUTATION: delete the NAME THE INSTRUMENT paragraph from `SYSTEM` -> this fails.
    """
    assert "NAME THE INSTRUMENT" in runner.SYSTEM
    assert "TWO MEASURES AGREEING PROVES NOTHING" in runner.SYSTEM


# ---- ASKING A QUESTION BACK ----------------------------------------------------------------------------
async def test_a_question_back_is_a_different_shape_and_the_turn_waits(tmp_path):
    """He asked for this explicitly. MUTATION: in `_run`, handle `question` by falling through to
    `_answer` -> `kind` becomes "answer", the job state becomes "done" and the thread holds no pending
    question, so three assertions here fail."""
    d = FakeDriver(state="printing")
    job, t, svc = await run_turn(d, [
        step(question={"question": "Does quality matter on this one?",
                       "why_i_need_it": "It decides how hard I can push the speed.",
                       "options": ["It is all on supports, go fast", "Keep it tidy"]}),
    ], tmp_path=tmp_path, message="can we hit 08:45?")
    assert job.state == runner.NEEDS_ANSWER
    assert job.result["kind"] == runner.QUESTION
    assert job.result["question"].startswith("Does quality")
    assert job.result["why_i_need_it"]
    assert len(job.result["options"]) == 2
    assert t.status == runner.NEEDS_ANSWER
    assert t.pending_question["question"] == job.result["question"]


async def test_the_ask_tool_mid_reasoning_also_ends_the_turn_as_a_question(tmp_path):
    """The worked example's question arrived in the MIDDLE, not at the start. MUTATION: delete the
    `name == ASK_TOOL` branch in `_do_calls` -> the tool returns a cheerful ok and the loop carries on,
    so the job ends "done" with no question and this fails."""
    d = FakeDriver(state="printing")
    job, t, _ = await run_turn(d, [
        step(calls=[call("read_printer_state", printer_id="sv08-max")]),
        step(calls=[call("ask_the_customer", question="Are these on supports?",
                         why_i_need_it="Supports mean I can trade surface finish for speed.")]),
    ], tmp_path=tmp_path)
    assert job.state == runner.NEEDS_ANSWER and job.result["kind"] == runner.QUESTION
    assert job.result["question"] == "Are these on supports?"


async def test_answering_clears_the_pending_question(tmp_path):
    """MUTATION: delete `thread.pending_question = None` in `_run` -> the phone keeps drawing a prompt
    that has already been answered."""
    d = FakeDriver(state="printing")
    tctx, _ = ctx_for(d)
    svc = ChatService(lambda: ChatToolContext(printers=tctx.printers, executor=tctx.executor),
                      store=ThreadStore(tmp_path / "threads"))
    t = svc.threads.create()
    j1 = svc.start(t, "push it", ScriptedProvider([
        step(question={"question": "How much does quality matter?", "why_i_need_it": "it sets the risk"})]))
    await j1.task
    t2 = svc.threads.get(t.id)
    assert t2.pending_question is not None
    j2 = svc.start(t2, "not much, it is all supports", ScriptedProvider([
        step(answer={"text": "Then we can push it.", "findings": []})]))
    await j2.task
    assert svc.threads.get(t.id).pending_question is None


# ---- MULTI-TURN STATE AND RESTART ----------------------------------------------------------------------
def test_a_thread_survives_a_restart(tmp_path):
    """MUTATION: make `ThreadStore.save` a no-op returning True -> nothing is on disk and this fails."""
    s1 = ThreadStore(tmp_path / "threads")
    t = s1.create()
    t.say("customer", "why is this slow?")
    o = Observer().add("rate", 9.94, "watched for 240 s", window_s=240.0)
    t.record([o])
    s1.save(t)
    back = ThreadStore(tmp_path / "threads").get(t.id)      # a different store object = a restarted hub
    assert back is not None
    assert back.turns[0].text == "why is this slow?"
    assert back.known_refs()["o1"].window_s == 240.0


def test_the_store_reads_a_running_thread_back_as_running(tmp_path):
    """The STORE must not editorialise. A reviewer's probe caught the first version doing the
    running-to-interrupted conversion inside `Thread.from_dict`, which runs on EVERY read -- so polling
    the transcript during a live turn told the phone the turn had been interrupted while it was still
    going. Only something that knows whether a loop is alive can make that call.

    MUTATION: put `if status == RUNNING: status = INTERRUPTED` back into `Thread.from_dict` -> this
    fails, and so does the mid-turn test below.
    """
    s = ThreadStore(tmp_path / "threads")
    t = s.create()
    t.status = thread_mod.RUNNING
    t.say("customer", "hi")
    s.save(t)
    assert ThreadStore(tmp_path / "threads").get(t.id).status == thread_mod.RUNNING


def test_a_turn_that_was_running_when_the_hub_died_reloads_as_interrupted(tmp_path):
    """The honest answer to "what happens when the hub restarts mid-conversation". A FRESH ChatService
    is what a restarted hub is: no live loops, so a thread whose file says `running` was interrupted.

    MUTATION: delete the `if t.status == RUNNING: t.status = INTERRUPTED` lines in
    `ChatService.thread` -> the thread reloads as "running" with no loop behind it and the phone polls
    a job id that will never finish. That is the spinner-forever failure; run this one alone.
    """
    s = ThreadStore(tmp_path / "threads")
    t = s.create()
    t.status = thread_mod.RUNNING
    t.say("customer", "why is this slow?")
    t.record([Observer().add("rate", 9.94, "watched for 240 s", window_s=240.0)])
    s.save(t)

    restarted = ChatService(lambda: None, store=ThreadStore(tmp_path / "threads"))
    back = restarted.thread(t.id)
    assert back.status == thread_mod.INTERRUPTED
    assert back.turns[0].text == "why is this slow?", "what it had already said is kept"
    assert back.known_refs()["o1"].window_s == 240.0, "and what it had measured is still citable"


async def test_polling_a_thread_mid_turn_says_running_not_interrupted(tmp_path):
    """The other half, and the one that was broken. MUTATION: do the conversion in `Thread.from_dict`,
    or have `ChatService.thread` ignore `_live` -> a live turn reports itself interrupted."""
    d = FakeDriver(state="printing")
    tctx, _ = ctx_for(d)
    svc = ChatService(lambda: ChatToolContext(printers=tctx.printers, executor=tctx.executor),
                      store=ThreadStore(tmp_path / "threads"))
    t = svc.threads.create()
    seen = []

    class Slow:
        async def complete_json(self, *a, **k):
            seen.append(svc.thread(t.id).status)        # read DURING the turn, as the phone would
            return step(answer={"text": "done", "findings": []})

    job = svc.start(t, "have a look", Slow())
    await job.task
    assert seen == [thread_mod.RUNNING], seen
    assert svc.thread(t.id).status == "idle", "and it goes back to idle when the turn ends"
    assert not svc.is_running(t.id), "the live slot is released"


async def test_two_turns_on_one_thread_cannot_race(tmp_path):
    """A double tap, or a retry after a slow 202. Each loop used to load its own copy of the thread and
    save it, last write winning, so one loop's measurements and answer vanished silently.

    MUTATION: delete the `is_running` check in `server.chat_turn` -> the second turn starts, and the
    turn count below is short by one side of the race. MUTATION 2: have `ChatService.thread` always
    load from disk -> two different objects again.
    """
    d = FakeDriver(state="printing")
    tctx, _ = ctx_for(d)
    svc = ChatService(lambda: ChatToolContext(printers=tctx.printers, executor=tctx.executor),
                      store=ThreadStore(tmp_path / "threads"))
    t = svc.threads.create()
    gate = asyncio.Event()

    class Waits:
        async def complete_json(self, *a, **k):
            await gate.wait()
            return step(answer={"text": "done", "findings": []})

    job = svc.start(t, "first", Waits())
    await asyncio.sleep(0)
    assert svc.is_running(t.id), "a running turn is visible to the route that must refuse the second"
    assert svc.thread(t.id) is t, "and it is the SAME object, so two writers cannot race"
    gate.set()
    await job.task
    assert not svc.is_running(t.id)


async def test_a_thread_is_released_even_when_the_turn_blows_up(tmp_path):
    """The `finally` behind the live slot. Without it a thread whose turn raised unexpectedly stays busy
    for the life of the hub, and every later turn on that conversation gets a 409 forever -- a
    conversation the customer can no longer use, with nothing on screen to say why.

    MUTATION: move the `_live.pop` out of `finally` into the normal path -> `is_running` stays True.
    """
    class Explodes:
        async def complete_json(self, *a, **k):
            raise RuntimeError("boom")

    d = FakeDriver(state="printing")
    tctx, _ = ctx_for(d)
    svc = ChatService(lambda: ChatToolContext(printers=tctx.printers, executor=tctx.executor),
                      store=ThreadStore(tmp_path / "threads"))
    t = svc.threads.create()
    job = svc.start(t, "hello", Explodes())
    await job.task
    assert job.state == runner.FAILED
    assert not svc.is_running(t.id), "the conversation must be usable again"


async def test_a_cancelled_turn_leaves_neither_the_job_nor_the_thread_claiming_to_run(tmp_path):
    """Hub shutdown mid-turn. MUTATION: drop the `job.state = FAILED` line from the `CancelledError`
    arm -> the job still says `running` after its loop has been cancelled, which is the same untrue
    thing this file refuses everywhere else."""
    d = FakeDriver(state="printing")
    tctx, _ = ctx_for(d)
    svc = ChatService(lambda: ChatToolContext(printers=tctx.printers, executor=tctx.executor),
                      store=ThreadStore(tmp_path / "threads"))
    t = svc.threads.create()

    class Hangs:
        async def complete_json(self, *a, **k):
            await asyncio.sleep(60)

    job = svc.start(t, "hello", Hangs())
    await asyncio.sleep(0)
    job.task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await job.task
    assert job.state == runner.FAILED, job.state
    assert not svc.is_running(t.id)
    assert ThreadStore(tmp_path / "threads").get(t.id).status == thread_mod.INTERRUPTED


def test_a_thread_file_naming_a_different_thread_is_not_that_thread(tmp_path):
    """MUTATION: delete the `t.id != thread_id` check in `ThreadStore.get` -> a renamed or hand-edited
    file is served under the wrong id."""
    s = ThreadStore(tmp_path / "threads")
    t = s.create()
    (tmp_path / "threads" / "someoneelse.json").write_text(json.dumps(t.to_dict()))
    assert s.get("someoneelse") is None


def test_pruning_keeps_the_most_recently_used_not_the_most_recently_made(tmp_path):
    """MUTATION: sort `ThreadStore.list` by `created` -> an old conversation someone is still using is
    thrown away."""
    now = [1000.0]
    s = ThreadStore(tmp_path / "threads", clock=lambda: now[0])
    old = s.create()
    for _ in range(thread_mod.KEEP_THREADS):
        now[0] += 1
        s.create()
    old.updated = now[0] + 100                 # used again just now
    s.save(old)
    s.prune()
    assert s.get(old.id) is not None, "the one that was used last must survive"


def test_the_replayed_transcript_trims_tool_results_but_never_a_measurement(tmp_path):
    """The transcript is replayed every turn because the providers are stateless, so it has to be
    trimmed -- but a trimmed observation would get a later finding demoted for the HUB's mistake.

    MUTATION: in `Thread.transcript`, set `keep_whole = set()` -> the most recent results lose their
    payloads and the model is replaying one-line summaries of the very measurements it is reasoning
    from. The first version only asserted that SOMETHING was trimmed, which that mutation survived.
    MUTATION 2: make `record` drop rows -> the `known_refs` assertion fails.
    """
    t = Thread("x", 0.0, 0.0)
    ob = Observer()
    for i in range(20):
        t.say("tool", f"line {i}\nmore detail", tool="read_printer_state",
              payload={"data": {"big": "x" * 500}})
        t.record([ob.add(f"thing {i}", i, "read once")])
    replayed = t.transcript()
    trimmed = [r for r in replayed if r.get("trimmed")]
    whole = [r for r in replayed if r["role"] == "tool" and not r.get("trimmed")]
    assert trimmed, "old tool results must be trimmed"
    assert all("payload" not in r for r in trimmed)
    assert len(whole) == thread_mod.FULL_TOOL_RESULTS, whole
    assert all("payload" in r for r in whole), "the RECENT results must survive whole"
    assert len(t.known_refs()) == 20, "every measurement stays citable"


# ---- THE TOOLS THEMSELVES ------------------------------------------------------------------------------
BY_LAYER = b"".join(
    [b";LAYER_CHANGE\n" + b"".join(f"EXCLUDE_OBJECT_START NAME=part_{n}\nG1 X1 Y1 F3600\n".encode()
                                   for n in range(41))
     for _ in range(5)])
BY_OBJECT = b"".join(
    [f"EXCLUDE_OBJECT_START NAME=part_{n}\n".encode() + b";LAYER_CHANGE\nG1 X1\n" * 30
     for n in range(6)])


async def test_stopping_early_on_a_by_layer_plate_yields_nothing(tmp_path):
    """Ledger W, the seventh finding, and the one where being wrong the permissive way destroys the plate.

    MUTATION: flip `per_layer > 1.5` to `per_layer < 1.5` -> a by-layer plate is reported as by-object,
    `sliced_by_layer` is False and the verdict promises finished parts that do not exist.
    """
    d = FileDriver(BY_LAYER, state="printing")
    tctx, _ = ctx_for(d)
    res = await printer_tools._check_stop_early(tctx, {"printer_id": "sv08-max"})
    assert res.ok
    assert res.data["sliced_by_layer"] is True
    assert res.data["distinct_objects_seen"] == 41
    assert res.data["objects_on_a_typical_layer"] > printer_tools.BY_LAYER_RATIO
    assert "zero usable parts" in res.message


MANY_LAYERS_FEW_OBJECTS = b"".join(
    [b"EXCLUDE_OBJECT_DEFINE NAME=part_%d\n" % n for n in range(4)]
    + [b";LAYER_CHANGE\n" + b"".join(f"EXCLUDE_OBJECT_START NAME=part_{n}\nG1 X1 Y1\n".encode()
                                     for n in range(4))
       for _ in range(200)])


async def test_a_by_layer_plate_with_many_layers_and_few_objects_is_still_by_layer(tmp_path):
    """THE BUG A REVIEWER'S PROBE FOUND, and the worst one in this change: four objects visited on every
    one of two hundred layers. The first version divided total distinct objects by total layer changes --
    4/200 = 0.02 -- and answered "sliced BY OBJECT, stopping leaves finished parts". That is the
    permissive answer on the plate where it throws every part away, and it was only ever right when the
    sample happened to hold few layers, which the original fixture (five layers) did.

    MUTATION: in `_check_stop_early`, replace the per-segment median with
    `per_layer = len(objects) / layers` -> this test fails and the by-layer test above still passes,
    which is precisely why the old fixture hid it. Run this one alone.
    """
    d = FileDriver(MANY_LAYERS_FEW_OBJECTS, state="printing")
    tctx, _ = ctx_for(d)
    res = await printer_tools._check_stop_early(tctx, {"printer_id": "sv08-max"})
    assert res.ok
    assert res.data["layer_changes_seen"] == 200
    assert res.data["distinct_objects_seen"] == 4
    assert res.data["objects_on_a_typical_layer"] == 4, res.data
    assert res.data["sliced_by_layer"] is True, res.data
    assert "zero usable parts" in res.message


async def test_the_verdict_is_measured_per_layer_not_over_the_whole_sample(tmp_path):
    """The property behind the fix, stated directly: the verdict must not move when the SAMPLE grows.

    MUTATION: any whole-sample ratio -> the two files below disagree, because one has forty times the
    layers of the other with the same shape per layer.
    """
    small = b"".join([b";LAYER_CHANGE\n" + b"".join(
        f"EXCLUDE_OBJECT_START NAME=p{n}\nG1 X1\n".encode() for n in range(4))] * 5)
    big = b"".join([b";LAYER_CHANGE\n" + b"".join(
        f"EXCLUDE_OBJECT_START NAME=p{n}\nG1 X1\n".encode() for n in range(4))] * 200)
    out = []
    for blob in (small, big):
        tctx, _ = ctx_for(FileDriver(blob, state="printing"))
        out.append((await printer_tools._check_stop_early(tctx, {"printer_id": "sv08-max"}))
                   .data["sliced_by_layer"])
    assert out == [True, True], out


async def test_stopping_early_on_a_by_object_plate_does_yield_parts(tmp_path):
    """The other direction, because the answer genuinely reverses. MUTATION: hardcode `by_layer = True`
    -> this fails."""
    d = FileDriver(BY_OBJECT, state="printing")
    tctx, _ = ctx_for(d)
    res = await printer_tools._check_stop_early(tctx, {"printer_id": "sv08-max"})
    assert res.data["sliced_by_layer"] is False, res.data
    assert "BY OBJECT" in res.message


async def test_a_file_that_says_neither_gets_an_i_do_not_know(tmp_path):
    """MUTATION: make the `not layers and not objects` branch return ok=True with a guess -> the model
    is handed a verdict nobody measured."""
    d = FileDriver(b"G1 X1 Y1\n" * 500, state="printing")
    tctx, _ = ctx_for(d)
    res = await printer_tools._check_stop_early(tctx, {"printer_id": "sv08-max"})
    assert res.ok is False
    assert "cannot tell" in res.message and "do not know" in res.message


async def test_an_anchored_pattern_matches_every_line_not_just_the_first(tmp_path):
    """`re.M`, which NOTHING pinned until a revert-check showed the mutation surviving unnoticed.

    This tool's own description tells the model to try `^M204`. Without MULTILINE, `^` matches only at
    the very start of a sampled chunk, so a file containing two `M204` lines returns ZERO matches --
    and this tool reads zero matches out loud as "the file never sets it, so a change to it persists
    for the rest of the print". That is a confidently wrong answer to the exact question the tool
    exists to answer, and it would have the assistant offering a mid-print change that cannot stick.

    MUTATION: compile with `re.I` only -> both anchored patterns below return 0 and this fails.
    """
    text = b"; header\nM204 S1000\nG1 X1 Y1\nM204 S2000\nG1 X2 Y2\n" * 20
    d = FileDriver(text, state="printing")
    tctx, _ = ctx_for(d)
    anchored = await printer_tools._search_running_file(
        tctx, {"printer_id": "sv08-max", "pattern": "^M204"})
    assert anchored.ok and anchored.data["matches_in_scanned"] == 40, anchored.data
    # And the same pattern unanchored agrees, so the count above is not an artefact of the anchor.
    plain = await printer_tools._search_running_file(
        tctx, {"printer_id": "sv08-max", "pattern": "M204"})
    assert plain.data["matches_in_scanned"] == 40, plain.data
    # A genuinely absent command still reads as absent.
    none = await printer_tools._search_running_file(
        tctx, {"printer_id": "sv08-max", "pattern": "^SET_VELOCITY_LIMIT"})
    assert none.data["matches_in_scanned"] == 0


async def test_searching_the_running_file_reports_count_and_spacing(tmp_path):
    """Ledger W, the sixth finding: a setting the slicer re-asserts cannot be changed mid-print, and
    nothing short of reading the file tells you which is which.

    MUTATION: delete the `median_bytes_between_matches` computation -> the model cannot tell a setting
    re-asserted every 1,230 bytes from one mentioned once.
    """
    text = b"".join(b"SET_VELOCITY_LIMIT ACCEL=20000\n" + b"G1 X1 Y1 E1\n" * 10 for _ in range(50))
    d = FileDriver(text, state="printing")
    tctx, _ = ctx_for(d)
    res = await printer_tools._search_running_file(
        tctx, {"printer_id": "sv08-max", "pattern": "SET_VELOCITY_LIMIT"})
    assert res.ok and res.data["matches_in_scanned"] == 50
    assert res.data["median_bytes_between_matches"] > 0
    assert res.observations and res.observations[0].window_s is None
    none = await printer_tools._search_running_file(
        tctx, {"printer_id": "sv08-max", "pattern": "SQUARE_CORNER_VELOCITY"})
    assert none.data["matches_in_scanned"] == 0, "the file never sets it, so a change would persist"


async def test_a_printer_that_will_not_hand_over_its_file_is_said_so_not_guessed(tmp_path):
    """MUTATION: in `_job_file`, return a fabricated empty path when the file cannot be fetched ->
    every search answers "0 matches", which reads as "the file never sets it" and is a confident lie
    that would have the assistant offering a mid-print change that cannot persist.

    Both ways a fetch can fail, because they are different sentences. The base `FakeDriver` raises
    `Unsupported` (this printer has no such thing), and `Silent` returns None (it has one and would not
    give it over).
    """
    class Silent(FakeDriver):
        async def fetch_job_file(self, dest_dir):
            return None

    unsupported = await printer_tools._search_running_file(
        ctx_for(FakeDriver(state="printing"))[0], {"printer_id": "sv08-max", "pattern": "G4"})
    assert unsupported.ok is False
    assert "does not offer that" in unsupported.message
    assert "cannot be known on this machine" in unsupported.message

    silent_ctx, _ = ctx_for(Silent(state="printing"))
    silent = await printer_tools._search_running_file(silent_ctx,
                                                      {"printer_id": "sv08-max", "pattern": "G4"})
    assert silent.ok is False
    assert "would not give me the file" in silent.message and "guess" in silent.message


async def test_a_file_that_cannot_be_fetched_is_not_re_fetched_every_step():
    """MUTATION: delete the `ctx.cache[key] = res.message` memo in `_job_file`'s Unsupported arm -> a
    turn that searches four times spawns four download attempts against a printer that has already
    said no. The live SV08 timed out twice tonight under concurrent readers; this is that lesson."""
    tries = []

    class Counting(FakeDriver):
        async def fetch_job_file(self, dest_dir):
            tries.append(1)
            raise Unsupported("files", "This printer does not expose the current job file.")

    tctx, _ = ctx_for(Counting(state="printing"))
    for _ in range(4):
        res = await printer_tools._search_running_file(tctx, {"printer_id": "sv08-max", "pattern": "G4"})
        assert res.ok is False
    assert len(tries) == 1, tries


async def test_measure_progress_refuses_a_window_too_short_to_mean_anything():
    """A 2-minute sample said 06:06 and a 4-minute one said 08:10. MUTATION: drop the
    `want < MIN_WINDOW_S` guard -> a 5-second sample produces a rate and a finish time."""
    d = FakeDriver(state="printing")
    tctx, _ = ctx_for(d)
    res = await printer_tools._measure_progress(tctx, {"printer_id": "sv08-max", "seconds": 5})
    assert res.ok is False
    assert "two hours apart" in res.message


async def test_measure_progress_stamps_the_window_on_its_measurement(monkeypatch):
    """The stamp is what lets a finish-time claim keep its badge, so it is the load-bearing field.

    MUTATION: drop `window_s=window` from the `ctx.observe` call in `_measure_progress` -> every
    finish-time claim built on it is demoted, which is the hub blaming the model for its own omission.
    """
    monkeypatch.setattr(printer_tools, "MIN_WINDOW_S", 0.2)
    monkeypatch.setattr(printer_tools, "MIN_RATE_WINDOW_S", 0.05)
    monkeypatch.setattr(printer_tools, "SAMPLE_GAP_S", 0.05)
    pcts = iter([0.70, 0.705, 0.71, 0.715, 0.72, 0.72, 0.72])

    class Moving(FakeDriver):
        async def status(self):
            p = await super().status()
            p["job"] = {"file": "plate.gcode", "progress": next(pcts, 0.72), "layer": 83,
                        "total_layers": 115, "started_at": 0, "eta_at": None, "eta_confidence": 0.5,
                        "thumbnail_url": None, "plastic_g": None, "tools_used": []}
            return p

    d = Moving(state="printing")
    tctx, _ = ctx_for(d)
    res = await printer_tools._measure_progress(tctx, {"printer_id": "sv08-max", "seconds": 0.3})
    assert res.ok, res.message
    assert res.observations[0].window_s and res.observations[0].window_s > 0
    assert res.data["window_s"] > 0 and res.data["samples"] >= 2
    assert "caveat" in res.data, "it must not read as a promise about the rest of the print"


async def test_measuring_a_printer_that_is_not_printing_is_refused():
    """MUTATION: delete the ACTIVE check -> a rate is reported for an idle machine."""
    d = FakeDriver(state="idle")
    tctx, _ = ctx_for(d)
    res = await printer_tools._measure_progress(tctx, {"printer_id": "sv08-max", "seconds": 200})
    assert res.ok is False and "not printing" in res.message


async def test_machine_limits_refuse_to_report_a_sawtooth_as_a_setting():
    """Ledger W's sixth finding, built into the tool rather than hoped for in the prompt.

    MUTATION: add `max_accel` to what `_read_machine_limits` returns from live state -> the model gets
    a number that is a sample of something the slicer re-asserts, and reports it as a setting.
    """
    class Limited(FakeDriver):
        async def travel_limits(self):
            return {"min": [-11, -1, -10], "max": [502, 505, 505]}

        async def temperature_limits(self):
            return {"bed_max_c": 120.0, "nozzle_max_c": 300.0}

    tctx, _ = ctx_for(Limited(state="printing"))
    res = await printer_tools._read_machine_limits(tctx, {"printer_id": "sv08-max"})
    assert res.ok
    body = res.data["limits"]
    assert body["travel"]["max"][0] == 502
    assert "max_accel" not in json.dumps(body["travel"]) + json.dumps(body["temperature"])
    assert "sample of something the slicer keeps changing" in body["not_here"]
    assert "read_config_file" in body["not_here"]


async def test_an_unsupported_read_is_not_reported_as_an_offline_printer():
    """"This printer cannot" and "I could not reach it" lead to different honest sentences.

    MUTATION: collapse `_driver_said_no` to one message -> the model tells a Bambu owner their printer
    is unreachable.
    """
    class NoConfig(FakeDriver):
        async def config_files(self):
            raise Unsupported("config files", "This printer does not expose them.")

    class Down(FakeDriver):
        async def config_files(self):
            raise PrinterOffline("no route to host", "Check it is on.")

    a = await printer_tools._list_config_files((ctx_for(NoConfig(state="idle"))[0]),
                                               {"printer_id": "sv08-max"})
    b = await printer_tools._list_config_files((ctx_for(Down(state="idle"))[0]),
                                               {"printer_id": "sv08-max"})
    assert "does not offer that" in a.message and "not a fault" in a.message
    assert "not reachable" in b.message and "do not guess" in b.message.lower()


async def test_an_unknown_printer_id_names_the_ones_that_exist():
    """MUTATION: drop the `known` list from `_driver`'s refusal -> the model guesses ids."""
    tctx, _ = ctx_for(FakeDriver(state="idle"))
    res = await printer_tools._read_printer_state(tctx, {"printer_id": "nope"})
    assert res.ok is False and "sv08-max" in res.message


async def test_progress_is_converted_from_a_fraction_once_and_the_unit_is_in_the_key():
    """The contract carries `job.progress` as 0-1. MUTATION: return `job.get("progress")` raw from
    `_state_facts` -> a 71% print is reported as 0.71% and every rate is wrong by 100x."""
    class WithJob(FakeDriver):
        async def status(self):
            p = await super().status()
            p["job"] = {"file": "p.gcode", "progress": 0.712, "layer": 83, "total_layers": 115,
                        "started_at": 0, "eta_at": None, "eta_confidence": 0.5, "thumbnail_url": None,
                        "plastic_g": None, "tools_used": []}
            p["speed_factor"] = 3.0
            return p

    tctx, _ = ctx_for(WithJob(state="printing"))
    res = await printer_tools._read_printer_state(tctx, {"printer_id": "sv08-max"})
    assert res.data["status"]["progress_pct"] == 71.2
    assert res.data["status"]["speed_factor_pct"] == 300.0


# ---- THE CUSTOMER'S OWN FILES --------------------------------------------------------------------------
# These two tools had NO tests: every other test passes `files=None`, so the wrappers were unpinned. The
# confinement itself belongs to `FileBrowser` and is tested in `test_filebrowse.py`; what is pinned here
# is chat's own behaviour on top of it.
async def test_browsing_without_a_file_browser_says_so_rather_than_crashing():
    tctx, _ = ctx_for(FakeDriver(state="idle"))
    assert tctx.files is None
    for tool, args in ((printer_tools._list_files, {}), (printer_tools._read_text_file, {"path": "/x"})):
        res = await tool(tctx, args)
        assert res.ok is False and "cannot" in res.message


async def test_listing_with_no_path_offers_the_places_and_a_bad_path_is_a_refusal(tmp_path):
    """MUTATION: drop the `except` in `_list_files` -> a path outside the allowed roots raises out of the
    tool instead of telling the model where it may look."""
    from printerpilot_hub.filebrowse import FileBrowser
    home = tmp_path / "home"
    (home / "Documents").mkdir(parents=True)
    (home / "Documents" / "notes.txt").write_text("hello")
    tctx, _ = ctx_for(FakeDriver(state="idle"))
    tctx.files = FileBrowser(home=home)

    places = await printer_tools._list_files(tctx, {})
    assert places.ok and places.data["places"], "it must say where it may look"

    listed = await printer_tools._list_files(tctx, {"path": str(home / "Documents")})
    assert listed.ok, listed.message
    assert any(e.get("name") == "notes.txt" for e in listed.data["listing"].get("entries", [])), listed.data

    out = await printer_tools._list_files(tctx, {"path": "/etc"})
    assert out.ok is False and "may look" in out.message


async def test_reading_a_text_file_refuses_a_binary_and_truncates_a_big_one(tmp_path, monkeypatch):
    """MUTATION: delete the NUL-byte check -> a binary file is decoded with `replace` and handed to the
    model as if it were text. MUTATION 2: drop the `+ 1` from the read -> `truncated` is never True and
    a cut-off file is presented as whole, which is the quiet kind of wrong.
    """
    from printerpilot_hub.filebrowse import FileBrowser
    home = tmp_path / "home"
    (home / "Documents").mkdir(parents=True)
    (home / "Documents" / "notes.txt").write_text("line one\nline two\n")
    (home / "Documents" / "blob.bin").write_bytes(b"PK\x03\x04\x00\x00binary")
    tctx, _ = ctx_for(FakeDriver(state="idle"))
    tctx.files = FileBrowser(home=home)
    docs = home / "Documents"

    ok = await printer_tools._read_text_file(tctx, {"path": str(docs / "notes.txt")})
    assert ok.ok and "line two" in ok.data["text"] and ok.data["truncated"] is False

    binary = await printer_tools._read_text_file(tctx, {"path": str(docs / "blob.bin")})
    assert binary.ok is False and "not a text file" in binary.message

    missing = await printer_tools._read_text_file(tctx, {"path": str(docs / "nope.txt")})
    assert missing.ok is False and "no file at" in missing.message

    monkeypatch.setattr(printer_tools, "MAX_TEXT_BYTES", 8)
    big = await printer_tools._read_text_file(tctx, {"path": str(docs / "notes.txt")})
    assert big.ok and big.data["truncated"] is True and len(big.data["text"]) == 8
    assert "first part only" in big.message, "the model must be told it is not the whole file"


async def test_a_read_outside_the_allowed_places_is_refused(tmp_path):
    """Chat adds no reach of its own: the confinement is FileBrowser's and this asserts chat keeps it.

    MUTATION: make `_read_text_file` open `raw` instead of `ctx.files.resolve(raw)` -> this reads
    /etc/hosts and hands it to the model.
    """
    from printerpilot_hub.filebrowse import FileBrowser
    home = tmp_path / "home"
    (home / "Documents").mkdir(parents=True)
    tctx, _ = ctx_for(FakeDriver(state="idle"))
    tctx.files = FileBrowser(home=home)
    for path in ("/etc/hosts", str(home / "Documents" / ".." / ".." / ".." / "etc" / "hosts")):
        res = await printer_tools._read_text_file(tctx, {"path": path})
        assert res.ok is False, f"{path} was readable"
        assert "/etc/hosts" not in res.data.get("text", ""), res.data


# ---- THE LOOP ------------------------------------------------------------------------------------------
async def test_an_unknown_tool_is_answered_in_words_not_an_exception():
    reg = ChatToolRegistry(list(printer_tools.TOOLS))
    res = await reg.call("make_me_a_sandwich", {}, ChatToolContext(printers=None, executor=None))
    assert res.ok is False and "There is no tool called" in res.message
    assert "read_printer_state" in res.message, "it must be told what there IS"


async def test_bad_arguments_are_answered_in_words():
    reg = ChatToolRegistry(list(printer_tools.TOOLS))
    missing = await reg.call("read_printer_state", {}, ChatToolContext(None, None))
    assert missing.ok is False and "'printer_id' is required" in missing.message
    stray = await reg.call("read_printer_state", {"printer_id": "sv08-max", "printer": "x"},
                           ChatToolContext(None, None))
    assert stray.ok is False and "'printer'" in stray.message and "printer_id" in stray.message
    wrong = await reg.call("read_printer_state", {"printer_id": 5}, ChatToolContext(None, None))
    assert wrong.ok is False and "must be a string" in wrong.message


@pytest.mark.parametrize("exc", [ZeroDivisionError, KeyError, RuntimeError, OSError, AttributeError,
                                 TypeError])
async def test_one_broken_tool_does_not_end_the_conversation(exc):
    """MUTATION: narrow the `except Exception` in `ChatToolRegistry.call` to ANY single class -> one of
    these six fails. The first version raised only `ZeroDivisionError`, so narrowing the catch to
    exactly that class survived it -- which is the "a test that passes with the change reverted" trap.
    """
    async def boom(ctx, args):
        raise exc("oops")

    reg = ChatToolRegistry([ChatTool("boom", "never", {"type": "object", "properties": {}}, boom)])
    res = await reg.call("boom", {}, ChatToolContext(None, None))
    assert res.ok is False and exc.__name__ in res.message
    assert "oops" not in res.message, "a tool's internal message is not shown"


async def test_the_loop_is_bounded_and_says_so_on_the_last_step(tmp_path):
    """Two separate things, and the first version only pinned the bound.

    MUTATION 1: change `range(self.max_steps + 1)` to `while True` -> the scripted provider runs dry and
    this fails with "more steps than scripted".
    MUTATION 2: set `last = False` -> `you_must_answer_now` is never true, so the model is never told it
    is out of room and the final assertion fails. That mutation SURVIVED the first version of this test,
    because the bound alone does not tell the model anything.
    """
    d = FakeDriver(state="printing")
    svc_steps = [step(calls=[call("read_printer_state", printer_id="sv08-max")])
                 for _ in range(runner.MAX_STEPS)]
    svc_steps.append(step(answer={"text": "I ran out of room to look further.", "findings": []}))
    tctx, _ = ctx_for(d)
    svc = ChatService(lambda: ChatToolContext(printers=tctx.printers, executor=tctx.executor),
                      store=ThreadStore(tmp_path / "threads"))
    t = svc.threads.create()
    p = ScriptedProvider(svc_steps)
    job = svc.start(t, "look at everything", p)
    await job.task
    assert job.state == runner.DONE
    assert len([s for s in job.steps if s["tool"] == "read_printer_state"]) == runner.MAX_STEPS
    asked = [json.loads(u)["you_must_answer_now"] for _, u in p.prompts]
    assert asked[-1] is True, "the last step must TELL it there is no room left"
    assert asked[:-1] == [False] * (len(asked) - 1)
    assert json.loads(p.prompts[0][1])["steps_left"] == runner.MAX_STEPS


async def test_a_model_that_never_answers_is_stopped_by_the_ceiling(tmp_path):
    """The bound has to hold against a model that keeps calling tools for ever, which is the only case
    where it is load-bearing at all.

    MUTATION: widen `range(self.max_steps + 1)` to anything larger -> the provider is called more than
    `MAX_STEPS + 1` times and this fails. (The sibling test above does NOT catch that widening, because
    its scripted model answers before the ceiling is reached. Measured: that mutation survived it.)
    """
    d = FakeDriver(state="printing")
    tctx, _ = ctx_for(d)
    svc = ChatService(lambda: ChatToolContext(printers=tctx.printers, executor=tctx.executor),
                      store=ThreadStore(tmp_path / "threads"))
    t = svc.threads.create()
    p = ScriptedProvider([step(calls=[call("read_printer_state", printer_id="sv08-max")])
                          for _ in range(runner.MAX_STEPS * 20)])
    job = svc.start(t, "keep looking for ever", p)
    await job.task
    assert len(p.prompts) <= runner.MAX_STEPS + 1, f"the loop ran {len(p.prompts)} times"
    assert job.state in (runner.DONE, runner.FAILED), job.state
    assert job.result is not None, "it must finish with something, not poll for ever"


async def test_running_out_of_steps_is_a_refusal_not_a_dead_job(tmp_path):
    """The last iteration asking for MORE tools used to just end the `for` loop, leaving the job in
    `running` with nothing behind it -- a spinner the phone polls forever, which is the single failure
    the whole job model exists to avoid. Found by a revert-check, not by reading the code.

    MUTATION: delete the `if last:` arm in `_run` -> the job never leaves `running` and this fails on
    the state. Run alone and watch it hang on nothing.
    """
    d = FakeDriver(state="printing")
    every_step_asks_for_more = [step(calls=[call("read_printer_state", printer_id="sv08-max")])
                                for _ in range(runner.MAX_STEPS + 1)]
    job, t, _ = await run_turn(d, every_step_asks_for_more, tmp_path=tmp_path)
    assert job.state == runner.FAILED, "a turn must always reach a terminal state"
    assert job.result["kind"] == runner.REFUSAL
    assert "ran out of room" in job.result["text"]
    assert job.result["fix"], "and it must say what to do about it"
    assert t.status == "idle", "the thread is not left claiming a turn is running"


async def test_a_provider_failure_becomes_a_refusal_not_a_dead_job(tmp_path):
    """A job that never leaves `running` is a spinner forever. MUTATION: delete the `except` arms in
    `_run` -> the job stays `running` and the phone polls it until the app is killed."""
    class Broken:
        async def complete_json(self, *a, **k):
            from printerpilot_hub.llm.errors import ProviderError
            raise ProviderError("Claude has used up this Mac's allowance for now.", "Try later.")

    d = FakeDriver(state="printing")
    tctx, _ = ctx_for(d)
    svc = ChatService(lambda: ChatToolContext(printers=tctx.printers, executor=tctx.executor),
                      store=ThreadStore(tmp_path / "threads"))
    t = svc.threads.create()
    job = svc.start(t, "hello", Broken())
    await job.task
    assert job.state == runner.FAILED
    assert job.result["kind"] == runner.REFUSAL
    assert "allowance" in job.result["text"]


async def test_a_model_that_says_nothing_useful_is_a_refusal_not_a_silent_done(tmp_path):
    d = FakeDriver(state="printing")
    job, t, _ = await run_turn(d, [step()], tmp_path=tmp_path)
    assert job.state == runner.FAILED and "without an answer" in job.result["text"]


async def test_the_steps_say_something_true_while_it_thinks(tmp_path):
    """HUB-API-EXTENSIONS 3c: "there is nothing to show the customer beyond a spinner".

    MUTATION: stop appending to `job.steps` in `_do_calls` -> the poll carries no progress at all.
    """
    d = FakeDriver(state="printing")
    job, t, _ = await run_turn(d, [
        step(note="Reading the printer", calls=[call("read_printer_state", printer_id="sv08-max")]),
        step(note="Searching the file", calls=[call("read_print_history")]),
        step(answer={"text": "done", "findings": []}),
    ], tmp_path=tmp_path)
    assert [s["tool"] for s in job.steps] == ["read_printer_state", "read_print_history"]
    assert job.steps[0]["note"] == "Reading the printer"


async def test_the_primer_needs_no_model_and_survives_an_unreadable_printer():
    """MUTATION: remove the try/except around `ctx.printers.printers()` in `build_primer` -> a
    conversation about the customer's files dies because a printer is down."""
    class Angry:
        entries = {}

        async def printers(self):
            raise RuntimeError("bus error")

        def get_driver(self, pid):
            return None

    out = await build_primer(ChatToolContext(printers=Angry(), executor=None))
    assert out["printers"] == []


async def test_the_primer_carries_the_live_figures_without_a_tool_call():
    """Design question 1: everything cheap arrives on turn one, everything bulky is a tool.

    MUTATION: delete the `**facts` spread in `build_primer` -> the model must spend a step reading state
    it could have been given, which on the worked example is a wasted round every turn.
    """
    class WithJob(FakeDriver):
        async def status(self):
            p = await super().status()
            p["job"] = {"file": "plate.gcode", "progress": 0.72, "layer": 83, "total_layers": 115,
                        "started_at": 0, "eta_at": "2025-04-21T08:10:00Z", "eta_confidence": 0.6,
                        "thumbnail_url": None, "plastic_g": None, "tools_used": []}
            p["speed_factor"] = 3.0
            return p

    tctx, _ = ctx_for(WithJob(state="printing"))
    out = await build_primer(tctx)
    p = out["printers"][0]
    assert p["state"] == "printing" and p["progress_pct"] == 72.0 and p["speed_factor_pct"] == 300.0
    assert p["file"] == "plate.gcode" and p["total_layers"] == 115
    assert out["safety"]["this_printer_is"] == "printing"
    assert "read_config_file" in out["where_the_speed_and_acceleration_ceilings_live"]


# ---- THE SEAM FOR THE TUNING ADVISOR -------------------------------------------------------------------
async def test_another_module_can_add_a_tool_without_touching_chat(tmp_path):
    """The seam the tuning advisor on `tune/why-is-this-print-slow` plugs into: three imported names and
    no edit to any file here.

    MUTATION: drop `registered_extras()` from `ChatService.registry` -> a registered tool is invisible
    and this fails.
    """
    calls = []

    async def advise(ctx, args):
        calls.append(args)
        o = ctx.observe("junction speed is the binding limit", 5.0,
                        "read square_corner_velocity from the printer's config") if ctx.observe else None
        return ChatToolResult(True, "square_corner_velocity is the limit, not the feedrate.",
                              {"lever": "square_corner_velocity"}, [o] if o else [])

    chat_tools.register(ChatTool("diagnose_slow_print", "Work out why a print is slow.",
                                 {"type": "object",
                                  "properties": {"printer_id": {"type": "string"}},
                                  "required": ["printer_id"]}, advise))
    try:
        d = FakeDriver(state="printing")
        job, t, _ = await run_turn(d, [
            step(calls=[call("diagnose_slow_print", printer_id="sv08-max")]),
            step(answer={"text": "It is the corners.", "findings": [
                {"claim": "square_corner_velocity is the binding limit", "basis": "measured",
                 "from": ["o1"]}]}),
        ], tmp_path=tmp_path)
        assert calls == [{"printer_id": "sv08-max"}]
        assert job.result["findings"][0]["basis"] == MEASURED
    finally:
        chat_tools._forget_extras()


def test_the_seam_refuses_a_tool_that_would_shadow_an_existing_one():
    """MUTATION: drop the duplicate-name check in `ChatToolRegistry.__init__` -> an extra tool silently
    replaces `printer_command`, which is the one with the write path."""
    chat_tools.register(ChatTool("printer_command", "shadow", {"type": "object", "properties": {}},
                                 lambda c, a: None))
    try:
        with pytest.raises(chat_tools.ChatToolError):
            ChatService(lambda: None).registry()
    finally:
        chat_tools._forget_extras()


@pytest.mark.parametrize("bad", [
    ChatTool("Bad Name", "s", {"type": "object", "properties": {}}, lambda c, a: None),
    ChatTool("ok_name", "", {"type": "object", "properties": {}}, lambda c, a: None),
    ChatTool("ok_name", "s", {"type": "array"}, lambda c, a: None)])
def test_the_seam_refuses_a_malformed_tool(bad):
    with pytest.raises(chat_tools.ChatToolError):
        chat_tools.register(bad)
    chat_tools._forget_extras()


# ---- THE ROUTES ----------------------------------------------------------------------------------------
@pytest.fixture
async def client(isolated_dirs):
    creds = MemoryStore()
    rec = RecordingStore(min_free_bytes=1)
    mgr = Manager(creds, store=rec, driver_factory=lambda fam: ManagedFake)
    ctx = Context(manager=mgr, executor=Executor(mgr.get_driver, AuditLog()),
                  cameras=CameraHub(mgr.driver_for_camera), store=rec,
                  tokens=TokenStore(), started=time.time())
    token = ctx.tokens.create("test")
    c = TestClient(TestServer(build_app(ctx)))
    await c.start_server()
    c.h = {"Authorization": f"Bearer {token}"}
    c.ctx = ctx
    yield c
    await ctx.cameras.close()
    await c.close()
    rec.close()


async def test_every_chat_route_needs_the_token(client):
    """MUTATION: add any /v1/chat path to `server.PUBLIC_PATHS` -> this fails on it."""
    for method, path in (("get", "/v1/chat/threads"), ("post", "/v1/chat/threads"),
                         ("get", "/v1/chat/threads/x"), ("delete", "/v1/chat/threads/x"),
                         ("post", "/v1/chat/threads/x/turns"), ("get", "/v1/chat/jobs/x")):
        r = await getattr(client, method)(path)
        assert r.status == 401, f"{method} {path} answered {r.status} with no token"


async def test_a_thread_is_created_listed_read_and_deleted(client):
    r = await client.post("/v1/chat/threads", headers=client.h)
    assert r.status == 201
    tid = (await r.json())["thread_id"]
    listed = await (await client.get("/v1/chat/threads", headers=client.h)).json()
    assert [t["thread_id"] for t in listed["threads"]] == [tid]
    got = await (await client.get(f"/v1/chat/threads/{tid}", headers=client.h)).json()
    assert got["transcript"] == [] and got["measured"] == []
    assert (await client.delete(f"/v1/chat/threads/{tid}", headers=client.h)).status == 200
    assert (await client.get(f"/v1/chat/threads/{tid}", headers=client.h)).status == 404


async def test_a_turn_answers_202_with_a_job_and_a_location(client, monkeypatch):
    """HUB-API-EXTENSIONS 3c, from the first line rather than inherited as a held request.

    MUTATION: change the `status=202` in `chat_turn` to 200, or drop the `Location` header -> fails.
    """
    tid = (await (await client.post("/v1/chat/threads", headers=client.h)).json())["thread_id"]
    monkeypatch.setattr("printerpilot_hub.server._ask_provider",
                        lambda req: _ready(ScriptedProvider([
                            step(answer={"text": "hello", "findings": []})])))
    r = await client.post(f"/v1/chat/threads/{tid}/turns", json={"message": "hi"}, headers=client.h)
    assert r.status == 202
    body = await r.json()
    assert r.headers["Location"] == f"/v1/chat/jobs/{body['job_id']}"
    assert body["state"] in (runner.QUEUED, runner.RUNNING, runner.DONE)
    for _ in range(80):                     # poll, as the phone does
        j = await (await client.get(f"/v1/chat/jobs/{body['job_id']}", headers=client.h)).json()
        if j["state"] in (runner.DONE, runner.FAILED, runner.NEEDS_ANSWER):
            break
        await asyncio.sleep(0.01)
    assert j["state"] == runner.DONE and j["result"]["kind"] == runner.ANSWER


def _ready(value):
    async def go(_request):
        return value, None
    return go(None)


async def test_a_second_turn_while_one_is_running_is_refused_with_409(client, monkeypatch):
    """The route-level half of the no-race rule. MUTATION: delete the `is_running` check in `chat_turn`
    -> the second POST answers 202 and two loops run on one thread."""
    tid = (await (await client.post("/v1/chat/threads", headers=client.h)).json())["thread_id"]
    gate = asyncio.Event()

    class Waits:
        async def complete_json(self, *a, **k):
            await gate.wait()
            return step(answer={"text": "done", "findings": []})

    monkeypatch.setattr("printerpilot_hub.server._ask_provider", lambda req: _ready(Waits()))
    first = await client.post(f"/v1/chat/threads/{tid}/turns", json={"message": "one"},
                              headers=client.h)
    assert first.status == 202
    second = await client.post(f"/v1/chat/threads/{tid}/turns", json={"message": "two"},
                               headers=client.h)
    assert second.status == 409, await second.text()
    body = await second.json()
    assert "still working" in body["reason"] and body["fix"]
    gate.set()
    job_id = (await first.json())["job_id"]
    for _ in range(200):
        j = await (await client.get(f"/v1/chat/jobs/{job_id}", headers=client.h)).json()
        if j["state"] in (runner.DONE, runner.FAILED, runner.NEEDS_ANSWER):
            break
        await asyncio.sleep(0.01)
    assert j["state"] == runner.DONE
    # And once it is finished the conversation accepts another turn: the refusal is not sticky.
    third = await client.post(f"/v1/chat/threads/{tid}/turns", json={"message": "three"},
                              headers=client.h)
    assert third.status == 202


async def test_a_retried_send_with_the_same_client_id_is_one_message(client, monkeypatch):
    """The phone retries a send it never heard back about, with the same `client_id`. The retry
    gets the first send's job; the message is saved and answered once. MUTATION: drop the `svc.duplicate` check in
    `chat_turn`, or stop passing `client_id=` to `start`."""
    tid = (await (await client.post("/v1/chat/threads", headers=client.h)).json())["thread_id"]
    gate, asked = asyncio.Event(), []

    class Waits:
        async def complete_json(self, *a, **k):
            asked.append(1)
            await gate.wait()
            return step(answer={"text": "done", "findings": []})

    monkeypatch.setattr("printerpilot_hub.server._ask_provider", lambda req: _ready(Waits()))
    body = {"message": "one", "client_id": "phone-msg-1"}
    first = await client.post(f"/v1/chat/threads/{tid}/turns", json=body, headers=client.h)
    again = await client.post(f"/v1/chat/threads/{tid}/turns", json=body, headers=client.h)
    assert first.status == 202 and again.status == 202, await again.text()
    job_id = (await first.json())["job_id"]
    assert (await again.json())["job_id"] == job_id
    gate.set()
    for _ in range(200):
        j = await (await client.get(f"/v1/chat/jobs/{job_id}", headers=client.h)).json()
        if j["state"] in (runner.DONE, runner.FAILED, runner.NEEDS_ANSWER):
            break
        await asyncio.sleep(0.01)
    late = await client.post(f"/v1/chat/threads/{tid}/turns", json=body, headers=client.h)
    assert late.status == 202 and (await late.json())["job_id"] == job_id
    got = await (await client.get(f"/v1/chat/threads/{tid}", headers=client.h)).json()
    assert [x["text"] for x in got["transcript"] if x["role"] == "customer"] == ["one"]
    assert len(asked) == 1


async def test_a_message_while_a_session_tab_is_starting_is_queued_not_409(client, monkeypatch):
    """A Claude session tab takes a message sent while it is still starting: the route no
    longer refuses it before `start` can queue it. MUTATION: put back the route's `is_running and not busy -> 409`
    without the `engine_wanted` condition."""
    tid = (await (await client.post("/v1/chat/threads", headers=client.h)).json())["thread_id"]
    gate = asyncio.Event()

    class Waits:
        async def complete_json(self, *a, **k):
            await gate.wait()
            return step(answer={"text": "done", "findings": []})

    monkeypatch.setattr("printerpilot_hub.server._ask_provider", lambda req: _ready(Waits()))
    first = await client.post(f"/v1/chat/threads/{tid}/turns", json={"message": "one"}, headers=client.h)
    assert first.status == 202
    svc = client.ctx.chat
    monkeypatch.setattr(svc, "engine_wanted", lambda provider: True)    # a session tab that has not started yet
    second = await client.post(f"/v1/chat/threads/{tid}/turns", json={"message": "two"}, headers=client.h)
    try:
        assert second.status == 202, await second.text()
        assert (await second.json())["job_id"] == (await first.json())["job_id"], "it joins the turn that is starting"
        got = await (await client.get(f"/v1/chat/threads/{tid}", headers=client.h)).json()
        assert [x["text"] for x in got["transcript"] if x["role"] == "customer"] == ["one", "two"], "saved at once"
    finally:
        svc._queued.clear()
        gate.set()
        await asyncio.sleep(0.1)


async def test_a_turn_with_no_message_is_refused_before_any_model_is_asked(client):
    tid = (await (await client.post("/v1/chat/threads", headers=client.h)).json())["thread_id"]
    r = await client.post(f"/v1/chat/threads/{tid}/turns", json={"message": "   "}, headers=client.h)
    assert r.status == 422


async def test_a_turn_on_a_thread_that_is_gone_is_404(client):
    r = await client.post("/v1/chat/threads/nosuch/turns", json={"message": "hi"}, headers=client.h)
    assert r.status == 404


async def test_a_turn_with_no_ai_set_up_says_so_in_plain_english(client):
    """A fresh hub has no provider. MUTATION: skip `_ask_provider` in `chat_turn` -> the turn starts and
    dies inside the loop instead of saying what to do about it."""
    tid = (await (await client.post("/v1/chat/threads", headers=client.h)).json())["thread_id"]
    r = await client.post(f"/v1/chat/threads/{tid}/turns", json={"message": "hi"}, headers=client.h)
    assert r.status == 422
    body = await r.json()
    assert "No AI is set up" in body["reason"] and "Sign in to Claude" in body["fix"]


async def test_a_thread_id_cannot_walk_out_of_the_chat_directory(isolated_dirs):
    """MUTATION: drop the `"/" in thread_id` guard in `ThreadStore.get` -> the traversal below reads
    the file planted outside the chat directory and serves it as a thread.

    The first version asserted `get("../../llm") is None` with nothing at that path, so it passed with
    the guard removed -- it was measuring an absent file, not a guard. A real thread file is now planted
    where the traversal would land, so only the guard can produce None.
    """
    store = ThreadStore()
    real = store.create()
    outside = store.dir.parent.parent / "escaped.json"
    outside.write_text(json.dumps({**real.to_dict(), "thread_id": "../../escaped"}))
    assert store.get("../../escaped") is None, "a traversal must not reach outside the chat directory"
    assert outside.is_file(), "and nothing may have been written over it either"
    (store.dir / ".hidden.json").write_text(json.dumps({**real.to_dict(), "thread_id": ".hidden"}))
    assert store.get(".hidden") is None
    assert store.get("") is None


# ---- NEEDS THE REAL CLI, so it is skipped by default ---------------------------------------------------
@pytest.mark.skip(reason="Spawns the real `claude` CLI against the customer's own subscription. It is the "
                         "only check here that cannot be faked -- it proves the chat route uses the SAME "
                         "ClaudeCLIProvider path as the rest of the hub, and therefore inherits "
                         "STRIP_ENV, so no API key and no Bedrock/Vertex variable can divert it onto "
                         "metered billing. Run it by hand on a Mac with Claude Code signed in: "
                         "pytest tests/test_chat_full_claude.py -k subscription --no-skip is not a thing, "
                         "so delete this marker locally instead.")
async def test_the_chat_route_goes_through_the_subscription_cli(tmp_path):
    from printerpilot_hub.llm.capabilities import ModelCapabilities
    from printerpilot_hub.llm.providers.claude_cli import ClaudeCLIProvider
    p = ClaudeCLIProvider(provider_id="claude_cli", base_url="", model="sonnet", key=None,
                          capabilities=ModelCapabilities())
    d = FakeDriver(state="idle")
    tctx, _ = ctx_for(d)
    svc = ChatService(lambda: ChatToolContext(printers=tctx.printers, executor=tctx.executor),
                      store=ThreadStore(tmp_path / "threads"))
    t = svc.threads.create()
    job = svc.start(t, "Which printers can you see? Answer and stop.", p)
    await job.task
    assert job.state == runner.DONE, job.result


def test_the_subscription_route_is_the_only_one_this_module_can_reach():
    """Cheap, unskipped, and the thing the skipped test is a proof OF: nothing in `chat/` names an API
    key, an endpoint override or a metered provider. MUTATION: add
    `os.environ["ANTHROPIC_API_KEY"] = ...` anywhere in chat/ -> this fails.

    The route itself takes whatever `_ask_provider` hands it, which is the hub's configured default and
    is `claude_cli` on a Mac with Claude Code signed in (llm/autodetect.py). This asserts chat adds no
    SECOND way in.
    """
    banned = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL", "ANTHROPIC_API_URL",
              "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX", "AWS_BEARER_TOKEN_BEDROCK",
              "create_subprocess", "subprocess.", "api_key", "aiohttp")
    root = Path(printer_tools.__file__).parent
    for f in sorted(root.glob("*.py")):
        text = f.read_text()
        for word in banned:
            assert word not in text, f"{f.name} mentions {word}: chat must reuse the existing LLM seam"
