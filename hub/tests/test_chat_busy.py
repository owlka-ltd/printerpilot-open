"""One turn at a time per conversation, and the guard that actually enforces it.

A reviewer found that `chat_turn` checked `is_running`, then AWAITED `_ask_provider`, and only then
called `start()`. A check followed by an await before the act is not a check: two requests arriving
together -- the double tap the guard exists for -- could both pass it. Losing one of two turns is not
cosmetic, because each loop saves the thread and the last writer erases the other's measurements and
its answer.
"""
import asyncio
import time

import pytest
from aiohttp.test_utils import TestClient, TestServer

from printerpilot_hub.audit import AuditLog
from printerpilot_hub.auth import TokenStore
from printerpilot_hub.camera import CameraHub
from printerpilot_hub.chat import runner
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


async def test_the_service_refuses_a_second_turn_atomically(tmp_path):
    """MUTATION: delete the `if thread.id in self._live: raise ChatBusy` lines from
    `ChatService.start` -> the second call starts a second loop and no exception is raised."""
    svc = _service(tmp_path)
    t = svc.threads.create()
    gate = asyncio.Event()
    job = svc.start(t, "first", Waits(gate))
    await asyncio.sleep(0)
    with pytest.raises(runner.ChatBusy):
        svc.start(t, "second", Waits(gate))
    gate.set()
    await job.task
    assert not svc.is_running(t.id), "and it is free again afterwards"


async def test_two_simultaneous_turns_give_exactly_one_202_and_one_409(tmp_path, isolated_dirs,
                                                                      monkeypatch):
    """Both requests genuinely in flight, which is what a double tap is. The provider is made slow on
    purpose so the await that opened the window is still there.

    MUTATION: remove the `ChatBusy` guard from `start` -> two 202s, and the later save erases one
    turn's work.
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
    try:
        tid = (await (await c.post("/v1/chat/threads", headers=h)).json())["thread_id"]
        gate = asyncio.Event()

        async def slow_provider(_request):
            await asyncio.sleep(0.05)          # the await that opened the window
            return Waits(gate), None

        monkeypatch.setattr("printerpilot_hub.server._ask_provider", slow_provider)
        a, b = await asyncio.gather(
            c.post(f"/v1/chat/threads/{tid}/turns", json={"message": "one"}, headers=h),
            c.post(f"/v1/chat/threads/{tid}/turns", json={"message": "two"}, headers=h))
        statuses = sorted([a.status, b.status])
        gate.set()
        assert statuses == [202, 409], statuses
        busy = (await (a if a.status == 409 else b).json())
        assert "still working" in busy["reason"] and busy["fix"]
    finally:
        gate.set()
        await ctx.cameras.close()
        await c.close()
        rec.close()
