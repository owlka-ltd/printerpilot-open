"""The tuning advisor reached from a full-Claude conversation (chat/tuning_tool.py): an adapter over ask/tuning.py.

THREAT MODEL: accidents. A wiring that leaves the tool unreachable, evidence read from a second store, a refusal that
reaches the model as "failed unexpectedly", or an adapter that grows a way to apply or send. Not adversarial.

Interpreter: hub/.venv/bin/python (the live hub's, read only). Real Ledger on a temp path, real bundled schema, real
chat registry and real HTTP route; the model is a scripted fake, no printer is driven, no network.
MUTATIONS are named on the tests that pin a rule."""
import ast
import json
import time
from pathlib import Path

import pytest

from aiohttp.test_utils import TestClient, TestServer

from printerpilot_hub.ask.reach import Reach
from printerpilot_hub.audit import AuditLog
from printerpilot_hub.auth import TokenStore
from printerpilot_hub.camera import CameraHub
from printerpilot_hub.chat import ChatService, tuning_tool
from printerpilot_hub.chat.tools import ChatToolContext, ChatToolRegistry, registered_extras
from printerpilot_hub.credentials import MemoryStore
from printerpilot_hub.executor import Executor
from printerpilot_hub.howwasit import AskStore
from printerpilot_hub.ledger import Ledger
from printerpilot_hub.manager import Manager
from printerpilot_hub.recorder import RecordingStore
from printerpilot_hub.server import Context, build_app
from printerpilot_hub.slicer.schema import load_schema
from printerpilot_hub.slicer.service import bundled_schema_path

from fakes import FakeDriver, ManagedFake

BASE = {"outer_wall_speed": "100", "enable_support": "0", "seam_position": "aligned"}


class FakeSlicer:
    def reach(self):
        return Reach(load_schema(bundled_schema_path()))


class Tripwire:
    """Stands in for the executor and fails the test if the tuning tool so much as looks at it."""
    def __getattr__(self, name):
        raise AssertionError(f"the tuning tool touched executor.{name}")


def ledger_with(tmp_path, pid, rows, *, settings=True):
    lg = Ledger(tmp_path / "ledger.sqlite")
    for i, (speed, outcome, mat) in enumerate(rows, 1):
        s = {**BASE, "outer_wall_speed": speed} if settings else None
        aid = lg.start_attempt(pid, settings=s, materials=[{"slot": "0", "type": mat}],
                               started_at=f"2026-10-{i:02d}T10:00:00Z")
        lg.finish_attempt(aid, outcome, ended_at=f"2026-10-{i:02d}T12:00:00Z")
    return lg


PETG = [("60", "success", "PETG"), ("80", "success", "PETG"), ("200", "failed", "PETG"), ("220", "failed", "PETG")]


def make_ctx(ledger, *, slicer=FakeSlicer(), asks=None, extra_printers=("a1",)):
    mgr = Manager(MemoryStore(), driver_factory=lambda fam: ManagedFake)
    for p in extra_printers:
        mgr.entries[p] = {"id": p, "host": "fake.local"}
    return ChatToolContext(printers=mgr, executor=Tripwire(), ledger=ledger, asks=asks, slicer=slicer)


@pytest.fixture(autouse=True)
def _tool_is_registered():
    """Other chat tests call `_forget_extras()` to clean up after themselves, which empties the process-wide list this
    tool registered into at import. Put it back if so; the import-time registration itself is pinned by the
    fresh-interpreter test below."""
    from printerpilot_hub.chat.tools import register
    if "tune_printer" not in [t.name for t in registered_extras()]:
        register(tuning_tool.TOOL)
    yield


def registry():
    return ChatService(lambda: None).registry()


# ---------------------------------------------------------------------------------------------- reachable
def test_importing_the_chat_package_alone_registers_the_tool():
    """The test module itself imports `tuning_tool`, which would hide a missing import in `chat/__init__.py`, so ask a
    fresh interpreter. MUTATION: delete the `tuning_tool` import line from chat/__init__.py -> this fails."""
    import subprocess
    import sys
    code = ("import printerpilot_hub.chat as c; from printerpilot_hub.chat.tools import registered_extras; "
            "print([t.name for t in registered_extras()])")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                         cwd=str(Path(__file__).resolve().parents[1]))
    assert "tune_printer" in out.stdout, out.stderr[-500:]


def test_a_conversation_is_offered_the_tool_and_it_is_not_a_printer_writer():
    """MUTATION: drop the `from . import tuning_tool` line in chat/__init__.py -> the tool is not offered."""
    d = {t["name"]: t for t in registry().describe()}
    assert "tune_printer" in d and d["tune_printer"]["changes_the_printer"] is False
    assert "printer_id" in d["tune_printer"]["arguments"]["required"]
    assert [t.name for t in registered_extras()].count("tune_printer") == 1


async def test_a_real_ledger_gives_a_proposal_through_the_chat_registry(tmp_path):
    """MUTATION: have `_run` build `LedgerEvidence(ctx.ledger)` without `ctx.asks`, and the rating test below fails;
    return `ChatToolResult(res.ok, res.message)` without `res.data` and this one fails."""
    lg = ledger_with(tmp_path, "a1", PETG)
    r = await registry().call("tune_printer", {"printer_id": "a1"}, make_ctx(lg))
    assert r.ok
    (c,) = r.data["proposals"]
    assert (c["key"], c["to"], c["applied"]) == ("outer_wall_speed", "80", False)
    assert r.data["applied"] is False and r.data["commands_sent"] == [] and r.data["needs_customer_yes"] is True
    assert r.proposal is None, "a tuning proposal is NOT a printer card; the slice flow shows its own plan card"


async def test_the_customers_rating_from_the_ask_store_reaches_the_analysis(tmp_path):
    """Two prints the ledger calls successes, which the customer rated poor: their word beats ours."""
    lg = ledger_with(tmp_path, "a1", [("60", "success", "PETG"), ("80", "success", "PETG"), ("200", "success", "PETG"),
                                      ("220", "success", "PETG")])
    atts = {a["attempt_id"]: a for a in lg.attempts("a1", 10)}
    bad = [aid for aid, a in atts.items() if a["started_at"] >= "2026-10-03"]

    class Asks:
        def recent(self, pid, n):
            return [{"rating": "poor", "attempts": [aid]} for aid in bad]
    without = await registry().call("tune_printer", {"printer_id": "a1"}, make_ctx(lg))
    with_r = await registry().call("tune_printer", {"printer_id": "a1"}, make_ctx(lg, asks=Asks()))
    assert without.data["status"] == "no_failures"
    assert with_r.data["status"] == "proposals" and with_r.data["proposals"][0]["to"] == "80"


# ---------------------------------------------------------------------------------------------- refusals are text
async def test_not_enough_evidence_arrives_as_the_tools_own_words_not_as_an_error(tmp_path):
    """The live ledger's old rows: no settings recorded. MUTATION: replace `res.message` in the adapter with a fixed
    string -> the wording assertions fail."""
    lg = ledger_with(tmp_path, "a1", PETG, settings=False)
    r = await registry().call("tune_printer", {"printer_id": "a1"}, make_ctx(lg))
    assert r.ok and r.data["proposals"] == [] and r.data["status"] == "not_enough_evidence"
    assert "do not have enough prints on this filament to say" in r.message
    assert "4 other PETG prints have no settings recorded" in r.message
    assert "failed unexpectedly" not in json.dumps(r.for_model())


async def test_every_way_it_cannot_run_is_a_readable_sentence_not_an_exception(tmp_path):
    lg = ledger_with(tmp_path, "a1", PETG)
    reg = registry()
    unknown = await reg.call("tune_printer", {"printer_id": "zz"}, make_ctx(lg))
    assert not unknown.ok and "'zz'" in unknown.message and "a1" in unknown.message
    no_id = await reg.call("tune_printer", {}, make_ctx(lg))
    assert not no_id.ok and "printer_id" in no_id.message
    no_ledger = await reg.call("tune_printer", {"printer_id": "a1"}, make_ctx(None))
    no_slicer = await reg.call("tune_printer", {"printer_id": "a1"}, make_ctx(lg, slicer=None))
    for r in (no_ledger, no_slicer):
        assert not r.ok and "cannot read its print history" in r.message and "do not suggest settings" in r.message

    class Boom:
        def reach(self):
            raise OSError("schema gone")
    broken = await reg.call("tune_printer", {"printer_id": "a1"}, make_ctx(lg, slicer=Boom()))
    assert not broken.ok and "OSError" in broken.message and "failed unexpectedly" not in broken.message

    class Unready:
        def reach(self):
            return Reach(None)
    unready = await reg.call("tune_printer", {"printer_id": "a1"}, make_ctx(lg, slicer=Unready()))
    assert not unready.ok and "cannot read its print history or the slicer's settings list" in unready.message


async def test_another_printers_prints_are_never_used(tmp_path):
    lg = ledger_with(tmp_path, "a1", PETG)
    r = await registry().call("tune_printer", {"printer_id": "b2"}, make_ctx(lg, extra_printers=("a1", "b2")))
    assert r.ok and r.data["status"] == "no_history" and r.data["proposals"] == []


# ---------------------------------------------------------------------------------------------- cannot reach a printer
async def test_it_never_touches_the_executor_or_a_driver(tmp_path):
    """`Tripwire` raises on any attribute access. MUTATION: add `ctx.executor.run` (or any attribute) to `_run`."""
    lg = ledger_with(tmp_path, "a1", PETG)
    r = await registry().call("tune_printer", {"printer_id": "a1"}, make_ctx(lg))
    assert r.ok


def test_the_adapter_imports_nothing_that_can_reach_a_printer_and_is_not_a_writer():
    """MUTATION: `from ..executor import Executor` in tuning_tool.py, or `writes=True` on TOOL."""
    tree = ast.parse(Path(tuning_tool.__file__).read_text())
    mods = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.ImportFrom):
            mods.add((n.module or "").split(".")[0] if n.level == 0 else n.module)
            mods.update(a.name for a in n.names)
        elif isinstance(n, ast.Import):
            mods.update(a.name for a in n.names)
    forbidden = {"executor", "drivers", "manager", "server", "Executor", "Manager"}
    assert not (mods & forbidden), mods & forbidden
    attrs = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
    assert "executor" not in attrs and "get_driver" not in attrs
    assert tuning_tool.TOOL.writes is False


# ---------------------------------------------------------------------------------------------- the real route
class Scripted:
    """A model that calls tune_printer once, then answers, and keeps what it was shown."""
    def __init__(self, args):
        self.args, self.seen = args, []

    async def complete_json(self, system, user, schema, *, max_tokens=2048):
        self.seen.append((system, user))
        if len(self.seen) == 1:
            return {"note": "", "question": None, "answer": None,
                    "tool_calls": [{"tool": "tune_printer", "args": self.args}]}
        return {"note": "", "tool_calls": [], "question": None, "answer": {"text": "ok", "findings": []}}


async def _through_http(tmp_path, monkeypatch, isolated_dirs, rows, *, settings=True):
    d = FakeDriver(state="idle")
    pid = d.identity["id"]
    creds = MemoryStore()
    rec = RecordingStore(min_free_bytes=1)
    mgr = Manager(creds, store=rec, driver_factory=lambda fam: ManagedFake)
    mgr.entries[pid] = {**d.identity, "host": "fake.local"}
    mgr.drivers[pid] = d
    mgr.connected.add(pid)
    ctx = Context(manager=mgr, executor=Executor(mgr.get_driver, AuditLog(), kill_switch=lambda: False),
                  cameras=CameraHub(mgr.driver_for_camera), store=rec, tokens=TokenStore(), started=time.time(),
                  ledger=ledger_with(tmp_path, pid, rows, settings=settings), asks=AskStore(tmp_path / "asks.sqlite"),
                  slicer=FakeSlicer())
    model = Scripted({"printer_id": pid})

    async def provider(_request):
        return model, None
    monkeypatch.setattr("printerpilot_hub.server._ask_provider", provider)
    c = TestClient(TestServer(build_app(ctx)))
    await c.start_server()
    h = {"Authorization": f"Bearer {ctx.tokens.create('test')}"}
    try:
        tid = (await (await c.post("/v1/chat/threads", headers=h)).json())["thread_id"]
        r = await c.post(f"/v1/chat/threads/{tid}/turns", json={"message": "why do my PETG prints fail?"}, headers=h)
        assert r.status == 202
        await ctx.chat.jobs[(await r.json())["job_id"]].task
    finally:
        await ctx.cameras.close()
        await c.close()
        rec.close()
    return model


async def test_a_conversation_over_the_real_route_reaches_the_tool_and_sees_a_proposal(tmp_path, monkeypatch,
                                                                                     isolated_dirs):
    """The wiring in `server._chat` (ledger, asks, slicer into the tool context). MUTATION: drop `slicer=_slicer(request)`
    from `server._chat` -> the model is shown the 'cannot read' refusal instead of a proposal."""
    model = await _through_http(tmp_path, monkeypatch, isolated_dirs, PETG)
    shown = model.seen[1][1]
    assert '"key":"outer_wall_speed"' in shown and '"to":"80"' in shown and '"applied":false' in shown
    assert '"commands_sent":[]' in shown


async def test_over_the_real_route_missing_settings_reaches_the_model_as_words(tmp_path, monkeypatch, isolated_dirs):
    model = await _through_http(tmp_path, monkeypatch, isolated_dirs, PETG, settings=False)
    assert "do not have enough prints on this filament to say" in model.seen[1][1]
