"""A conversation turn can name a file in the customer's own file space (POST /v1/chat/threads/{id}/turns, `file`).

Nothing here reaches a model: the provider is scripted and records what it was shown. The REAL FileBrowser is used,
rooted in a temp home, so containment is the real gate and not a stub.
"""
import json
import os
import time

import pytest
from aiohttp.test_utils import TestClient, TestServer

from printerpilot_hub.audit import AuditLog
from printerpilot_hub.auth import TokenStore
from printerpilot_hub.camera import CameraHub
from printerpilot_hub.credentials import MemoryStore
from printerpilot_hub.executor import Executor
from printerpilot_hub.filebrowse import FileBrowser
from printerpilot_hub.manager import Manager
from printerpilot_hub.recorder import RecordingStore
from printerpilot_hub.server import Context, build_app

from fakes import ManagedFake

GCODE = "G28\nM104 S215\n; UNIQUE_MARKER_7731\nG1 X10 Y10 E1\n"


class Recording:
    kind = "fake"

    def __init__(self, steps=None):
        self.steps = list(steps or [])
        self.prompts = []

    async def complete_json(self, system, user, schema, *, max_tokens=2048):
        self.prompts.append(user)
        if self.steps:
            return self.steps.pop(0)
        return {"note": "", "tool_calls": [], "question": None, "answer": {"text": "done", "findings": []}}


async def _client(tmp_path, monkeypatch, provider):
    home = tmp_path / "home"
    (home / "PrinterPilot").mkdir(parents=True)
    (home / "Documents").mkdir()
    (home / "Library" / "Keychains").mkdir(parents=True)
    (home / ".ssh").mkdir()
    (home / "Documents" / "benchy.gcode").write_text(GCODE)
    (home / "Documents" / "part.3mf").write_bytes(b"PK\x03\x04\x00\x00")
    (home / ".ssh" / "id_rsa").write_text("SECRET_KEY_MATERIAL")
    (home / "Library" / "Keychains" / "login.keychain").write_text("kc")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "other.gcode").write_text("G28\n")
    (home / "Documents" / "sneaky.gcode").symlink_to(outside / "other.gcode")
    creds = MemoryStore()
    rec = RecordingStore(min_free_bytes=1)
    mgr = Manager(creds, store=rec, driver_factory=lambda fam: ManagedFake)
    ctx = Context(manager=mgr, executor=Executor(mgr.get_driver, AuditLog()),
                  cameras=CameraHub(mgr.driver_for_camera), store=rec,
                  tokens=TokenStore(), started=time.time(),
                  files=FileBrowser(home=home, volumes=tmp_path / "Volumes", extra=[],
                                    pinned=home / "PrinterPilot"))
    token = ctx.tokens.create("test")

    async def _prov(_request):
        return provider, None

    monkeypatch.setattr("printerpilot_hub.server._ask_provider", _prov)
    c = TestClient(TestServer(build_app(ctx)))
    await c.start_server()
    h = {"Authorization": f"Bearer {token}"}
    tid = (await (await c.post("/v1/chat/threads", headers=h)).json())["thread_id"]
    return c, ctx, rec, h, tid, home


async def _close(c, ctx, rec):
    await ctx.cameras.close()
    await c.close()
    rec.close()


async def test_a_path_outside_the_file_space_is_refused(tmp_path, monkeypatch, isolated_dirs):
    """MUTATION: in `_chat_attached_file` replace `ctx.files.resolve(path)` with `os.path.realpath(path)` (no
    containment) -> /etc/hosts and the ssh key are accepted (202) and this goes red."""
    prov = Recording()
    c, ctx, rec, h, tid, home = await _client(tmp_path, monkeypatch, prov)
    try:
        for bad in ["/etc/hosts", str(home / ".ssh" / "id_rsa"), str(home / "Library" / "Keychains" / "login.keychain"),
                    str(home / "Documents" / ".." / ".ssh" / "id_rsa"), "relative/benchy.gcode",
                    str(home / "Documents" / "sneaky.gcode")]:    # a symlink in a shared folder that leads out
            r = await c.post(f"/v1/chat/threads/{tid}/turns", json={"message": "what is this?", "file": {"path": bad}},
                             headers=h)
            assert r.status in (400, 403), (bad, r.status)
        assert prov.prompts == [], "a refused file must not cost a model call"
    finally:
        await _close(c, ctx, rec)


async def test_a_sibling_prefix_directory_is_not_inside_the_home(tmp_path, monkeypatch, isolated_dirs):
    """The containment is on real path components, not a string prefix: `<home>-evil/x` shares the prefix `<home>`.
    MUTATION: change `_inside` in filebrowse.py to `path.startswith(root)` -> this goes red."""
    prov = Recording()
    c, ctx, rec, h, tid, home = await _client(tmp_path, monkeypatch, prov)
    try:
        evil = tmp_path / "home-evil"
        evil.mkdir()
        (evil / "x.gcode").write_text("G28\n")
        r = await c.post(f"/v1/chat/threads/{tid}/turns", json={"message": "hi", "file": {"path": str(evil / "x.gcode")}},
                         headers=h)
        assert r.status == 403
    finally:
        await _close(c, ctx, rec)


async def test_a_gcode_file_reaches_the_assistant_and_its_contents_do_not_ride_the_message(tmp_path, monkeypatch,
                                                                                         isolated_dirs):
    """The model is shown the file's path, and a follow-up step reads it through read_text_file and gets the text.
    MUTATION A: drop `attached_file=attached` in `chat_turn` -> no path in the prompt, red.
    MUTATION B: in `_run` stop passing `payload` to thread.say -> same."""
    path = None
    def read_it():
        return {"note": "", "question": None, "answer": None,
                "tool_calls": [{"tool": "read_text_file", "args": {"path": path}}]}
    prov = Recording([read_it])
    # steps may be callables in our own Recording: resolve lazily
    async def complete(system, user, schema, *, max_tokens=2048):
        prov.prompts.append(user)
        if prov.steps:
            n = prov.steps.pop(0)
            return n() if callable(n) else n
        return {"note": "", "tool_calls": [], "question": None, "answer": {"text": "done", "findings": []}}
    prov.complete_json = complete
    c, ctx, rec, h, tid, home = await _client(tmp_path, monkeypatch, prov)
    try:
        path = str(home / "Documents" / "benchy.gcode")
        msg = "why is the first layer rough?"
        r = await c.post(f"/v1/chat/threads/{tid}/turns", json={"message": msg, "file": {"path": path}}, headers=h)
        assert r.status == 202, await r.text()
        await ctx.chat.job((await r.json())["job_id"]).task
        first = json.loads(prov.prompts[0])
        cust = [t for t in first["conversation"] if t["role"] == "customer"][0]
        assert cust["text"] == msg, "the message is the customer's words only"
        assert os.path.realpath(path) == cust["payload"]["attached_file"]["path"]
        assert cust["payload"]["attached_file"]["kind"] == "gcode"
        assert "UNIQUE_MARKER_7731" not in prov.prompts[0], "contents must not ride the turn"
        assert "UNIQUE_MARKER_7731" in prov.prompts[1], "the tool read the file and the model was shown it"
    finally:
        await _close(c, ctx, rec)


async def test_a_turn_without_a_file_is_unchanged(tmp_path, monkeypatch, isolated_dirs):
    prov = Recording()
    c, ctx, rec, h, tid, home = await _client(tmp_path, monkeypatch, prov)
    try:
        r = await c.post(f"/v1/chat/threads/{tid}/turns", json={"message": "hello"}, headers=h)
        assert r.status == 202
        await ctx.chat.job((await r.json())["job_id"]).task
        cust = [t for t in json.loads(prov.prompts[0])["conversation"] if t["role"] == "customer"][0]
        assert "payload" not in cust
    finally:
        await _close(c, ctx, rec)


async def test_a_malformed_or_missing_file_is_a_plain_422_or_404(tmp_path, monkeypatch, isolated_dirs):
    prov = Recording()
    c, ctx, rec, h, tid, home = await _client(tmp_path, monkeypatch, prov)
    try:
        r = await c.post(f"/v1/chat/threads/{tid}/turns", json={"message": "x", "file": {"path": 5}}, headers=h)
        assert r.status == 422
        r = await c.post(f"/v1/chat/threads/{tid}/turns",
                         json={"message": "x", "file": {"path": str(home / "Documents" / "gone.gcode")}}, headers=h)
        assert r.status == 404
        r = await c.post(f"/v1/chat/threads/{tid}/turns",
                         json={"message": "x", "file": {"path": str(home / "Documents")}}, headers=h)
        assert r.status == 404
    finally:
        await _close(c, ctx, rec)
