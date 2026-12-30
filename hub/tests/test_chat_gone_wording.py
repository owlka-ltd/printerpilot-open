"""The words a customer sees when a conversation no longer exists (the phone shows `reason` as-is)."""
import time

from aiohttp.test_utils import TestClient, TestServer

from printerpilot_hub.audit import AuditLog
from printerpilot_hub.auth import TokenStore
from printerpilot_hub.camera import CameraHub
from printerpilot_hub.credentials import MemoryStore
from printerpilot_hub.executor import Executor
from printerpilot_hub.manager import Manager
from printerpilot_hub.recorder import RecordingStore
from printerpilot_hub.server import Context, build_app

from fakes import ManagedFake


async def test_a_missing_conversation_says_it_is_no_longer_on_this_hub(isolated_dirs):
    """MUTATION: put "not on this hub any more" back in `_chat_thread` -> the reason differs."""
    mgr = Manager(MemoryStore(), store=RecordingStore(min_free_bytes=1), driver_factory=lambda fam: ManagedFake)
    rec = mgr.store
    ctx = Context(manager=mgr, executor=Executor(mgr.get_driver, AuditLog()),
                  cameras=CameraHub(mgr.driver_for_camera), store=rec,
                  tokens=TokenStore(), started=time.time())
    h = {"Authorization": f"Bearer {ctx.tokens.create('test')}"}
    c = TestClient(TestServer(build_app(ctx)))
    await c.start_server()
    try:
        r = await c.get("/v1/chat/threads/doesnotexist", headers=h)
        assert r.status == 404
        assert (await r.json())["reason"] == "That conversation is no longer on this hub."
    finally:
        await ctx.cameras.close()
        await c.close()
        rec.close()
