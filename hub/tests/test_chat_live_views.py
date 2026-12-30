"""What a LIVE conversation looks like from the outside, and what may not happen to it.

Two reviewer findings, both ordinary-use and both about the same root: three routes read the thread
store directly, and the store reads from disk, so it cannot tell "a turn is running" from "a turn was
running when the hub died". `GET /v1/chat/threads` showed a working conversation as `interrupted`, and
`DELETE` during a turn removed the file that the loop's very next per-step save wrote straight back.
"""
import asyncio
import time

import pytest
from aiohttp.test_utils import TestClient, TestServer

from printerpilot_hub.audit import AuditLog
from printerpilot_hub.auth import TokenStore
from printerpilot_hub.camera import CameraHub
from printerpilot_hub.chat import thread as thread_mod
from printerpilot_hub.chat.runner import ChatService
from printerpilot_hub.chat.thread import ThreadStore
from printerpilot_hub.chat.tools import ChatToolContext
from printerpilot_hub.credentials import MemoryStore
from printerpilot_hub.executor import Executor
from printerpilot_hub.manager import Manager
from printerpilot_hub.recorder import RecordingStore
from printerpilot_hub.server import Context, build_app

from fakes import FakeDriver, ManagedFake


def _answer():
    return {"note": "", "tool_calls": [], "question": None,
            "answer": {"text": "done", "findings": []}}


class Waits:
    def __init__(self, gate):
        self.gate = gate

    async def complete_json(self, *a, **k):
        await self.gate.wait()
        return _answer()


def _service(tmp_path):
    d = FakeDriver(state="printing")
    mgr = Manager(MemoryStore(), driver_factory=lambda fam: ManagedFake)
    pid = d.identity["id"]
    mgr.entries[pid] = {**d.identity, "host": "fake.local"}
    mgr.drivers[pid] = d
    mgr.connected.add(pid)
    ex = Executor(mgr.get_driver, AuditLog(), kill_switch=lambda: False)
    return ChatService(lambda: ChatToolContext(printers=mgr, executor=ex),
                       store=ThreadStore(tmp_path / "threads"))


async def test_the_list_shows_a_live_turn_as_running(tmp_path):
    """MUTATION: have `ChatService.list` return `self.threads.list()` -> the live row reads
    `interrupted` while the loop is working, which is what the route used to show.
    MUTATION 2: put the running-to-interrupted conversion back in `Thread.from_dict` -> the same,
    because the disk copy is converted before the live one can stand in for it.
    """
    svc = _service(tmp_path)
    t = svc.threads.create()
    gate = asyncio.Event()
    job = svc.start(t, "have a look", Waits(gate))
    await asyncio.sleep(0)
    rows = {r.id: r for r in svc.list()}
    assert rows[t.id].status == thread_mod.RUNNING, rows[t.id].status
    gate.set()
    await job.task
    assert {r.id: r.status for r in svc.list()}[t.id] == "idle"


async def test_the_list_still_reports_a_thread_a_restart_interrupted(tmp_path):
    """The other half: with no live loop behind it, `running` on disk means a restart killed it.

    MUTATION: drop the conversion loop from `ChatService.list` -> a dead thread is listed as running
    for ever and the phone keeps waiting on a turn that is gone.
    """
    store = ThreadStore(tmp_path / "threads")
    t = store.create()
    t.status = thread_mod.RUNNING
    t.say("customer", "why is this slow?")
    store.save(t)
    restarted = _service(tmp_path)
    assert {r.id: r.status for r in restarted.list()}[t.id] == thread_mod.INTERRUPTED


async def test_deleting_a_conversation_mid_turn_is_refused_rather_than_undone(tmp_path,
                                                                             isolated_dirs,
                                                                             monkeypatch):
    """Deleting the file does not stop the loop, and the loop saves per STEP, so the conversation came
    back. A customer's delete silently undone is worse than being asked to wait.

    MUTATION: remove the `is_running` check from `chat_thread_delete` -> the delete answers 200 and the
    thread is on disk again once the turn finishes, so the final assertion fails.
    """
    creds = MemoryStore()
    rec = RecordingStore(min_free_bytes=1)
    mgr = Manager(creds, store=rec, driver_factory=lambda fam: ManagedFake)
    ctx = Context(manager=mgr, executor=Executor(mgr.get_driver, AuditLog()),
                  cameras=CameraHub(mgr.driver_for_camera), store=rec,
                  tokens=TokenStore(), started=time.time())
    token = ctx.tokens.create("test")
    c = TestClient(TestServer(build_app(ctx)))
    await c.start_server()
    h = {"Authorization": f"Bearer {token}"}
    gate = asyncio.Event()
    try:
        tid = (await (await c.post("/v1/chat/threads", headers=h)).json())["thread_id"]
        monkeypatch.setattr("printerpilot_hub.server._ask_provider",
                            lambda _r: _ready((Waits(gate), None)))
        started = await c.post(f"/v1/chat/threads/{tid}/turns", json={"message": "hi"}, headers=h)
        assert started.status == 202
        gone = await c.delete(f"/v1/chat/threads/{tid}", headers=h)
        assert gone.status == 409, await gone.text()
        gate.set()
        for _ in range(200):
            j = await (await c.get(f"/v1/chat/jobs/{(await started.json())['job_id']}",
                                   headers=h)).json()
            if j["state"] in ("done", "failed", "needs_answer"):
                break
            await asyncio.sleep(0.01)
        # Now it deletes, and STAYS deleted.
        assert (await c.delete(f"/v1/chat/threads/{tid}", headers=h)).status == 200
        await asyncio.sleep(0.05)
        assert (await c.get(f"/v1/chat/threads/{tid}", headers=h)).status == 404
    finally:
        gate.set()
        await ctx.cameras.close()
        await c.close()
        rec.close()


def test_from_dict_reads_the_status_back_verbatim():
    """`Thread.from_dict` must NOT convert `running`, and this is the only place that can pin it.

    The conversion belongs to `ChatService`, which is the only thing that knows whether a loop is
    alive. Doing it in `from_dict` was the bug. But every ROUTE now goes through the service, which
    overlays the live object, so a regression in `from_dict` is invisible end to end -- the two
    behaviour tests above pass either way, measured. A direct unit test is therefore the honest way to
    hold the line, rather than a comment asserting a property nothing checks.

    MUTATION: convert `running` to `interrupted` in `Thread.from_dict` -> this fails.
    """
    raw = {"thread_id": "abc", "created": 1.0, "updated": 2.0, "status": thread_mod.RUNNING,
           "transcript": [], "measured": []}
    assert thread_mod.Thread.from_dict(raw).status == thread_mod.RUNNING


def _ready(value):
    async def go():
        return value
    return go()
