"""PrinterPilot developing itself from chat: the hub's side of devd (chat/dev_tools.py, the /notes route, and the
deterministic routing of Release / Not yet / answers). devd itself is faked here by a tiny local HTTP server.

Each test names the mutation it catches.
"""
from __future__ import annotations

import json
import time

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from printerpilot_hub import paths
from printerpilot_hub.audit import AuditLog
from printerpilot_hub.auth import TokenStore
from printerpilot_hub.camera import CameraHub
from printerpilot_hub.chat import dev_tools
from printerpilot_hub.chat.runner import ChatService
from printerpilot_hub.credentials import MemoryStore
from printerpilot_hub.executor import Executor
from printerpilot_hub.manager import Manager
from printerpilot_hub.recorder import RecordingStore
from printerpilot_hub.server import Context, build_app

from fakes import ManagedFake

DEVD_TOKEN = "devd-test-token-0123456789"


class NoModel:
    """A provider that must never be asked: a devd reply is routed in plain code."""
    calls = 0

    async def complete_json(self, *a, **k):
        NoModel.calls += 1
        raise AssertionError("the model was asked to handle a reply that devd's routing should have taken")


async def _ready(v):
    return v, None


@pytest.fixture
async def devd(isolated_dirs, tmp_path, monkeypatch):
    """A fake devd on loopback, recording every call."""
    seen: list[tuple[str, str, dict]] = []

    async def any_route(request: web.Request) -> web.Response:
        body = await request.json() if request.can_read_body else {}
        seen.append((request.method, request.path, body, request.headers.get(dev_tools.TOKEN_HEADER)))
        if request.path == "/v1/jobs" and request.method == "POST":
            return web.json_response({"job": {"id": "1022-abc123", "state": "queued"}}, status=201)
        if request.path == "/v1/release":
            return web.json_response({"ok": True, "message": "Releasing 1 change(s) now."})
        if request.path == "/v1/hold":
            return web.json_response({"ok": True, "message": "Holding."})
        return web.json_response({"ok": True})

    app = web.Application()
    app.router.add_route("*", "/{tail:.*}", any_route)
    srv = TestServer(app)
    await srv.start_server()
    tok = tmp_path / "devd-token"
    tok.write_text(DEVD_TOKEN)
    monkeypatch.setenv("PRINTERPILOT_DEVD_TOKEN_FILE", str(tok))
    (paths.config_dir() / "developer.json").write_text(json.dumps(
        {"developer_mode": True, "devd_url": f"http://127.0.0.1:{srv.port}"}))
    srv.seen = seen
    yield srv
    await srv.close()


@pytest.fixture
async def client(isolated_dirs):
    creds = MemoryStore()
    rec = RecordingStore(min_free_bytes=1)
    mgr = Manager(creds, store=rec, driver_factory=lambda fam: ManagedFake)
    ctx = Context(manager=mgr, executor=Executor(mgr.get_driver, AuditLog()),
                  cameras=CameraHub(mgr.driver_for_camera), store=rec, tokens=TokenStore(), started=time.time())
    token = ctx.tokens.create("test")
    c = TestClient(TestServer(build_app(ctx)))
    await c.start_server()
    c.h = {"Authorization": f"Bearer {token}"}
    c.ctx = ctx
    yield c
    await ctx.cameras.close()
    await c.close()
    rec.close()


async def _thread(client) -> str:
    return (await (await client.post("/v1/chat/threads", headers=client.h)).json())["thread_id"]


# ---- who gets the tools ---------------------------------------------------------------------------------------
def test_the_dev_tools_exist_only_for_a_developer_turn():
    """MUTATION: add dev_tools.TOOLS to the registry unconditionally -> a customer's chat could start code changes."""
    plain = ChatService(lambda: None).registry().names()
    dev = ChatService(lambda: None).registry(developer=True).names()
    for name in ("answer_change", "change_status", "release_change", "stop_dev", "start_dev"):
        assert name not in plain
        assert name in dev
    # NEW work goes to the reference app: devd takes no new job from chat.
    for name in ("request_change", "follow_up_change"):
        assert name not in plain and name not in dev


async def test_developer_mode_off_means_no_dev_tools_even_for_the_owner(client, monkeypatch):
    """MUTATION: drop the `developer_mode_on()` check in `server._is_developer` -> every hub gets them."""
    seen = {}
    real = ChatService.start

    def spy(self, *a, **k):
        seen["developer"] = k.get("developer")
        return real(self, *a, **k)

    monkeypatch.setattr(ChatService, "start", spy)
    monkeypatch.setattr("printerpilot_hub.server._ask_provider", lambda req: _ready(NoModel()))
    tid = await _thread(client)
    await client.post(f"/v1/chat/threads/{tid}/turns", headers=client.h, json={"message": "hello"})
    assert seen["developer"] is False


async def test_developer_mode_on_and_the_owners_token_gets_them(client, devd, monkeypatch):
    """MUTATION: make `_is_developer` always False -> request_change is unreachable for the user."""
    seen = {}
    real = ChatService.start

    def spy(self, *a, **k):
        seen["developer"] = k.get("developer")
        return real(self, *a, **k)

    monkeypatch.setattr(ChatService, "start", spy)
    monkeypatch.setattr("printerpilot_hub.server._ask_provider", lambda req: _ready(NoModel()))
    tid = await _thread(client)
    await client.post(f"/v1/chat/threads/{tid}/turns", headers=client.h, json={"message": "hello"})
    assert seen["developer"] is True


async def test_an_account_token_that_is_not_the_owner_does_not_get_them(client, devd, monkeypatch):
    """MUTATION: treat any account-bound token as the owner -> a reset hub keeps honouring an old account."""
    seen = {}
    real = ChatService.start

    def spy(self, *a, **k):
        seen["developer"] = k.get("developer")
        return real(self, *a, **k)

    monkeypatch.setattr(ChatService, "start", spy)
    monkeypatch.setattr("printerpilot_hub.server._ask_provider", lambda req: _ready(NoModel()))
    other = client.ctx.tokens.create("phone", account="apple:someone-else")
    tid = await _thread(client)
    await client.post(f"/v1/chat/threads/{tid}/turns", headers={"Authorization": f"Bearer {other}"},
                      json={"message": "hello"})
    assert seen["developer"] is False


# ---- the /notes route -----------------------------------------------------------------------------------------
async def test_notes_need_devds_token(client, devd):
    """MUTATION: drop the DEVD check in `chat_note` -> any paired phone (or nothing at all) can write as devd."""
    tid = await _thread(client)
    r = await client.post(f"/v1/chat/threads/{tid}/notes", json={"text": "hi"})
    assert r.status == 401
    r = await client.post(f"/v1/chat/threads/{tid}/notes", headers=client.h, json={"text": "hi"})
    assert r.status == 403
    r = await client.post(f"/v1/chat/threads/{tid}/notes", headers={dev_tools.TOKEN_HEADER: "wrong"},
                          json={"text": "hi"})
    assert r.status == 401


async def test_devds_token_opens_nothing_but_reads_and_notes(client, devd):
    """MUTATION: let `_is_devd` accept any method -> devd's token could start chat turns, send commands, etc."""
    h = {dev_tools.TOKEN_HEADER: DEVD_TOKEN}
    assert (await client.post("/v1/chat/threads", headers=h)).status == 401
    assert (await client.get("/v1/chat/threads", headers=h)).status == 200


async def test_a_note_lands_in_the_conversation_and_a_question_becomes_pending(client, devd):
    """MUTATION: drop the pending_question write in `ChatService.add_note` -> the user's 'Release' goes to the model."""
    tid = await _thread(client)
    h = {dev_tools.TOKEN_HEADER: DEVD_TOKEN}
    r = await client.post(f"/v1/chat/threads/{tid}/notes", headers=h,
                          json={"text": "Writing the change.", "job_id": "1022-abc123"})
    assert r.status == 201
    r = await client.post(f"/v1/chat/threads/{tid}/notes", headers=h, json={
        "text": "Release this?", "job_id": "1022-abc123",
        "question": {"question": "Release this?", "options": ["Release", "Not yet"], "devd_kind": "release",
                     "devd_job": "1022-abc123", "devd_jobs": ["1022-abc123"]}})
    assert r.status == 201
    got = await (await client.get(f"/v1/chat/threads/{tid}", headers=client.h)).json()
    texts = [t.get("text") for t in got["transcript"]]
    assert texts == ["Writing the change.", "Release this?"]
    assert got["transcript"][1]["payload"]["options"] == ["Release", "Not yet"]
    assert got["pending_question"]["devd_kind"] == "release"
    assert got["status"] == "needs_answer"


async def test_a_note_to_a_deleted_conversation_is_404(client, devd):
    """MUTATION: create a thread on demand -> devd's outbox would retry into a conversation the user deleted."""
    r = await client.post("/v1/chat/threads/nope/notes", headers={dev_tools.TOKEN_HEADER: DEVD_TOKEN},
                          json={"text": "x"})
    assert r.status == 404


# ---- Release / Not yet / answers are routed in plain code --------------------------------------------------------
async def _pending(client, kind: str, job="1022-abc123") -> str:
    tid = await _thread(client)
    await client.post(f"/v1/chat/threads/{tid}/notes", headers={dev_tools.TOKEN_HEADER: DEVD_TOKEN}, json={
        "text": "q", "job_id": job, "question": {"question": "q", "options": ["Release", "Not yet"],
                                                 "devd_kind": kind, "devd_job": job, "devd_jobs": [job]}})
    return tid


async def _wait(client, tid):
    for _ in range(100):
        got = await (await client.get(f"/v1/chat/threads/{tid}", headers=client.h)).json()
        if got["status"] != "running":
            return got
        import asyncio
        await asyncio.sleep(0.05)
    raise AssertionError("turn never finished")


async def test_release_reply_releases_without_asking_the_model(client, devd, monkeypatch):
    """MUTATION: remove the `route_pending` call in `ChatService._run` -> the model decides whether to deploy."""
    NoModel.calls = 0
    monkeypatch.setattr("printerpilot_hub.server._ask_provider", lambda req: _ready(NoModel()))
    tid = await _pending(client, "release")
    r = await client.post(f"/v1/chat/threads/{tid}/turns", headers=client.h, json={"message": "Release"})
    assert r.status == 202
    got = await _wait(client, tid)
    assert ("POST", "/v1/release", {"job_ids": ["1022-abc123"]}, DEVD_TOKEN) in devd.seen
    assert NoModel.calls == 0
    assert "Releasing" in got["transcript"][-1]["text"]


async def test_not_yet_holds(client, devd, monkeypatch):
    monkeypatch.setattr("printerpilot_hub.server._ask_provider", lambda req: _ready(NoModel()))
    tid = await _pending(client, "release")
    await client.post(f"/v1/chat/threads/{tid}/turns", headers=client.h, json={"message": "Not yet"})
    await _wait(client, tid)
    assert [s[1] for s in devd.seen] == ["/v1/hold"]


async def test_an_answer_goes_to_the_developer_verbatim(client, devd, monkeypatch):
    """MUTATION: send the answer through the model instead -> the user's words reach the developer paraphrased."""
    monkeypatch.setattr("printerpilot_hub.server._ask_provider", lambda req: _ready(NoModel()))
    tid = await _pending(client, "answer")
    await client.post(f"/v1/chat/threads/{tid}/turns", headers=client.h,
                      json={"message": "Use the shorter wording, the second one"})
    await _wait(client, tid)
    assert ("POST", "/v1/jobs/1022-abc123/answer", {"text": "Use the shorter wording, the second one"},
            DEVD_TOKEN) in devd.seen


async def test_a_non_developer_reply_is_never_routed_to_devd(client, devd, monkeypatch):
    """MUTATION: route devd replies without checking `job.developer` -> a non-owner could release."""
    monkeypatch.setattr("printerpilot_hub.server._ask_provider", lambda req: _ready(NoModel()))
    tid = await _pending(client, "release")
    (paths.config_dir() / "developer.json").write_text(json.dumps({"developer_mode": False}))
    await client.post(f"/v1/chat/threads/{tid}/turns", headers=client.h, json={"message": "Release"})
    await _wait(client, tid)
    assert devd.seen == []


async def test_an_unrelated_reply_to_the_release_question_goes_to_the_model_not_a_deploy():
    """MUTATION: treat any reply as Release -> 'what does it change?' would deploy."""
    assert await dev_tools.route_pending({"devd_kind": "release", "devd_jobs": ["x"]}, "what does it change?") is None


def test_a_change_to_printerpilot_is_handed_to_owlka_only_in_a_developer_conversation():
    """request_change became the engine's hand_to_owlka: offered to the developer's
    conversation, working in PrinterPilot's repository; never to a customer's.
    MUTATION: make `may_hand_off` return True -> a customer's chat could start code changes; red."""
    from types import SimpleNamespace
    from printerpilot_hub.chat.session import SessionMcp

    class Reg:
        def describe(self):
            return []

    def offered(developer):
        m = SessionMcp(Reg(), None, SimpleNamespace(id="T1", turns=[]), SimpleNamespace(developer=developer, note=""),
                       lambda t: None, gate_dir=Path("/tmp"))
        return "hand_to_owlka" in [t["name"] for t in m.tools()], m
    yes, m = offered(True)
    assert yes and m.hand_off_cwd.endswith("/code/PrinterPilot")
    assert offered(False)[0] is False


async def test_devd_down_is_said_plainly(isolated_dirs, tmp_path, monkeypatch):
    """MUTATION: let DevdUnavailable escape -> the registry reports a generic tool failure instead."""
    tok = tmp_path / "t"
    tok.write_text("x")
    monkeypatch.setenv("PRINTERPILOT_DEVD_TOKEN_FILE", str(tok))
    (paths.config_dir() / "developer.json").write_text(json.dumps({"developer_mode": True,
                                                                   "devd_url": "http://127.0.0.1:9"}))
    from printerpilot_hub.chat.tools import ChatToolContext
    tool = next(t for t in dev_tools.TOOLS if t.name == "change_status")
    res = await tool.run(ChatToolContext(printers=None, executor=None, thread_id="T"), {})
    assert not res.ok and "not running" in res.message


# ---- slice 1b / 1c contract: follow-ups, videos for the owner, devd pictures, pushes -----------------------------
import base64
from pathlib import Path

MP4_HEAD = b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom" + b"\x00" * 64
PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR4nGNgYGD4DwABBAEAhs6Y3QAAAABJRU5ErkJggg==")


async def _upload(client, tid, raw, name):
    r = await client.post(f"/v1/chat/threads/{tid}/attachments", headers=client.h,
                          json={"name": name, "size_bytes": len(raw)})
    if r.status != 201:
        return r.status, await r.json()
    b = await r.json()
    aid = b["attachment_id"]
    await client.post(f"/v1/chat/threads/{tid}/attachments/{aid}/chunks", headers=client.h,
                      json={"index": 0, "data_b64": base64.b64encode(raw).decode()})
    r = await client.post(f"/v1/chat/threads/{tid}/attachments/{aid}/complete", headers=client.h)
    return r.status, {**b, **(await r.json())}


async def test_anyone_can_send_a_video(client):
    """Every customer may send a video (any file, up to 4 GB and the Mac's free space); it was the owner with
    developer mode only. MUTATION: put the developer-only video check back -> 415, red."""
    tid = await _thread(client)
    status, body = await _upload(client, tid, MP4_HEAD, "clip.mp4")
    assert status == 200 and body["kind"] == "video", body
    r = await client.post(f"/v1/chat/threads/{tid}/attachments", headers=client.h,
                          json={"name": "big.mp4", "size_bytes": 50 * 1024 * 1024})
    assert r.status == 201


async def test_the_owner_with_developer_mode_can_send_a_video(client, devd):
    """MUTATION: refuse videos -> the user cannot send the developer a screen recording."""
    tid = await _thread(client)
    status, body = await _upload(client, tid, MP4_HEAD, "clip.mp4")
    assert status == 200 and body["kind"] == "video" and body["max_bytes"] >= 2 * 1024 * 1024 * 1024


async def test_a_devd_picture_lands_in_the_turn_and_comes_back_in_pieces(client, devd, tmp_path):
    """MUTATION: drop the image handling in chat_note, or the GET route -> the app has no screenshot to show."""
    tid = await _thread(client)
    shot = tmp_path / "queue.png"
    shot.write_bytes(PNG * 1)
    r = await client.post(f"/v1/chat/threads/{tid}/notes", headers={dev_tools.TOKEN_HEADER: DEVD_TOKEN},
                          json={"text": "Here is the queue screen on your printers.", "job_id": "1022-abc123",
                                "image": {"path": str(shot), "name": "queue.png"}})
    assert r.status == 201
    got = await (await client.get(f"/v1/chat/threads/{tid}", headers=client.h)).json()
    img = got["transcript"][-1]["payload"]["image"]
    assert img["kind"] == "image" and img["name"] == "queue.png"
    out, off = b"", 0
    while True:
        part = await (await client.get(f"/v1/chat/threads/{tid}/attachments/{img['attachment_id']}",
                                       params={"offset": off, "length": 30}, headers=client.h)).json()
        out += base64.b64decode(part["data_b64"])
        off += part["length"]
        if part["done"]:
            break
    assert out == PNG
    for i in range(8):                                    # devd's pictures do not use up the user's 8 attachments
        st, _ = await _upload(client, tid, PNG, f"p{i}.png")
        assert st == 200


async def test_the_attachment_route_serves_a_shown_file_to_its_own_conversation_only(client):
    """A file the agent SHOWED (claude_tab ``show_file``: a PDF, not a picture) is read back whole through the route, so
    the phone can open and share it; an id from one conversation is not served under another. Was "pictures only" until
    then, when the agent became able to show any file. MUTATION: restore the picture-only check -> 404, red."""
    import base64
    import tempfile
    from printerpilot_hub.chat import attachments as att
    tid, other = await _thread(client), await _thread(client)
    pdf = b"%PDF-1.4\n" + bytes(range(256)) * 10
    with tempfile.TemporaryDirectory() as d:
        src = Path(d) / "plate.pdf"
        src.write_bytes(pdf)
        shown = att.AttachmentStore().add_shown(tid, src, "plate.pdf")
    assert shown["kind"] == "file"
    r = await client.get(f"/v1/chat/threads/{tid}/attachments/{shown['attachment_id']}?offset=0&length=393216",
                         headers=client.h)
    assert r.status == 200
    body = await r.json()
    assert base64.b64decode(body["data_b64"]) == pdf and body["done"] and body["kind"] == "file"
    r = await client.get(f"/v1/chat/threads/{other}/attachments/{shown['attachment_id']}", headers=client.h)
    assert r.status == 404


async def test_look_at_attachment_points_at_a_video_without_reading_it(client, devd, monkeypatch):
    """A video is never read into memory or sent to a vision model; the agent is told where it is and to pull frames.
    MUTATION: drop the kind check -> a multi-GB video is read into memory and sent to a vision model."""
    from printerpilot_hub.chat import attachments as att, attachment_tool
    from printerpilot_hub.chat.tools import ChatToolContext
    tid = await _thread(client)
    st, body = await _upload(client, tid, MP4_HEAD, "clip.mp4")
    monkeypatch.setattr(att.AttachmentStore, "read_bytes",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("read the video")))
    res = await attachment_tool.TOOL.run(ChatToolContext(printers=None, executor=None, thread_id=tid, attachments=att.AttachmentStore()),
                    {"attachment_id": body["attachment_id"]})
    assert res.ok and "ffmpeg" in res.message and "clip.mp4" in res.message


async def test_a_devd_push_carries_the_thread_and_job(client, devd, monkeypatch):
    """MUTATION: drop thread_id from the push data -> tapping it cannot open the conversation (contract section 3)."""
    sent = []

    async def fake_send(**k):
        sent.append(k)
        return []

    monkeypatch.setattr(client.ctx.notices.sender, "send", fake_send)
    tid = await _thread(client)
    r = await client.post(f"/v1/chat/threads/{tid}/notes", headers={dev_tools.TOKEN_HEADER: DEVD_TOKEN},
                          json={"text": "Ready to release", "job_id": "1022-abc123", "push": "A change is ready"})
    assert r.status == 201
    assert sent[0]["event"] == "dev_job" and sent[0]["data"] == {"thread_id": tid, "job_id": "1022-abc123"}


async def test_one_damaged_attachment_record_does_not_block_uploads(client):
    """Review of #210. MUTATION: json.loads the meta files unguarded -> one bad file and every upload in that
    conversation fails."""
    tid = await _thread(client)
    st, body = await _upload(client, tid, PNG, "a.png")
    assert st == 200
    from printerpilot_hub.chat import attachments as att
    meta = next(att.AttachmentStore()._dir(tid).glob("*.json"))
    meta.write_text("{not json")
    st, _ = await _upload(client, tid, PNG, "b.png")
    assert st == 200
