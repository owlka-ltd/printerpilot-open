"""A photo or file from the PHONE reaches the assistant, directly and through the relay (chat/attachments.py).

The provider is scripted and records what it is shown; its `describe_image` records the exact bytes it was handed, so
"the photo reached the AI" is asserted on the bytes and not on a status code. The relay path drives the hub's real
`tunnel.call_route`, which is the function a sealed relay request lands in.
"""
import base64
import json
import os

import pytest

from printerpilot_hub import paths, relay_client
from printerpilot_hub.chat import attachments as att
from printerpilot_hub.llm.capabilities import ModelCapabilities
from printerpilot_hub.tunnel import call_route

from test_chat_attached_file import Recording, _client, _close

PNG = b"\x89PNG\r\n\x1a\n" + bytes(range(256)) * 3500          # ~0.9 MB: three chunks, not one


class Seeing(Recording):
    def __init__(self, steps=None, vision=True):
        super().__init__(steps)
        self.capabilities = ModelCapabilities(vision=vision, provider="fake", model="m")
        self.seen = []

    async def describe_image(self, image, prompt, *, system="", max_tokens=1024):
        self.seen.append((bytes(image), prompt))
        return "The first layer has lifted at one corner."


@pytest.fixture(autouse=True)
def _tool_is_registered():
    """Other chat tests call `_forget_extras()`, which empties the process-wide list `look_at_attachment` registered into at
    import (test_chat_full_claude.py does, three times). Put it back if so; the import-time registration itself is pinned
    by the fresh-interpreter test below. Same guard as test_chat_tuning_tool.py."""
    from printerpilot_hub.chat import attachment_tool
    from printerpilot_hub.chat.tools import register, registered_extras
    if "look_at_attachment" not in [t.name for t in registered_extras()]:
        register(attachment_tool.TOOL)
    yield


def test_importing_the_chat_package_alone_registers_the_tool():
    """This module imports `attachment_tool` itself, which would hide a missing import in chat/__init__.py, so ask a fresh
    interpreter. MUTATION: delete the `attachment_tool` import line from chat/__init__.py -> this fails."""
    import subprocess
    import sys
    from pathlib import Path
    code = ("import printerpilot_hub.chat as c; from printerpilot_hub.chat.tools import registered_extras; "
            "print([t.name for t in registered_extras()])")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                         cwd=str(Path(__file__).resolve().parents[1]))
    assert "look_at_attachment" in out.stdout, out.stderr[-500:]


def _look(aid):
    return {"note": "", "question": None, "answer": None,
            "tool_calls": [{"tool": "look_at_attachment", "args": {"attachment_id": aid, "question": "what is wrong?"}}]}


async def _direct(c, h, tid, name, data):
    r = await c.post(f"/v1/chat/threads/{tid}/attachments", json={"name": name, "size_bytes": len(data)}, headers=h)
    assert r.status == 201, await r.text()
    meta = await r.json()
    step = meta["chunk_bytes"]
    for i, off in enumerate(range(0, len(data), step)):
        rc = await c.post(f"/v1/chat/threads/{tid}/attachments/{meta['attachment_id']}/chunks",
                          json={"index": i, "data_b64": base64.b64encode(data[off:off + step]).decode()}, headers=h)
        assert rc.status == 200, await rc.text()
    done = await c.post(f"/v1/chat/threads/{tid}/attachments/{meta['attachment_id']}/complete", headers=h)
    return meta["attachment_id"], done


async def _ask(c, ctx, h, tid, aid):
    r = await c.post(f"/v1/chat/threads/{tid}/turns", json={"message": "what is wrong with this?",
                                                              "file": {"attachment_id": aid}}, headers=h)
    assert r.status == 202, await r.text()
    await ctx.chat.job((await r.json())["job_id"]).task


async def test_a_photo_reaches_the_assistant_on_a_direct_connection(tmp_path, monkeypatch):
    """MUTATION A: make `chat_turn` ignore `attachment_id` (pass None) -> no attachment on the turn, red.
    MUTATION B: make `_look` skip `describe_image` -> the bytes never arrive, red."""
    prov = Seeing([lambda: None])
    steps = []
    prov.steps = steps
    c, ctx, rec, h, tid, home = await _client(tmp_path, monkeypatch, prov)
    try:
        aid, done = await _direct(c, h, tid, "bed.png", PNG)
        assert done.status == 200 and (await done.json())["kind"] == "image"
        steps.append(_look(aid))
        await _ask(c, ctx, h, tid, aid)
        assert prov.seen and prov.seen[0][0] == PNG, "the AI was handed exactly the bytes the phone sent"
        assert prov.seen[0][1] == "what is wrong?"
        cust = [t for t in json.loads(prov.prompts[0])["conversation"] if t["role"] == "customer"][0]
        assert cust["payload"]["attached_file"]["attachment_id"] == aid
        assert "lifted at one corner" in prov.prompts[1], "and the model was shown what the picture showed"
    finally:
        await _close(c, ctx, rec)


async def test_a_photo_reaches_the_assistant_over_the_relay(tmp_path, monkeypatch):
    """The same upload, but every request goes through `tunnel.call_route` as ONE JSON body, as a sealed relay request does.
    Also asserts every body fits the relay frame after the sealing inflation (x4/3) -- the reason it is chunked at all.
    MUTATION A: raise CHUNK_BYTES to 2 MB in attachments.py and have the sender use it -> a frame over the limit, red.
    MUTATION B: drop the route registration for /chunks -> 404 through the tunnel, red."""
    prov = Seeing()
    c, ctx, rec, h, tid, home = await _client(tmp_path, monkeypatch, prov)
    app = c.server.app
    try:
        async def via(method, path, body=None):
            if body is not None:
                sealed_estimate = len(json.dumps(body)) * 4 // 3
                assert sealed_estimate < relay_client.MAX_FRAME_BYTES, f"{path} would close the relay socket"
            return await call_route(app, "phone-1", method, path, None, body)

        s, meta = await via("POST", f"/v1/chat/threads/{tid}/attachments", {"name": "bed.png", "size_bytes": len(PNG)})
        assert s == 201, meta
        aid, step = meta["attachment_id"], meta["chunk_bytes"]
        for i, off in enumerate(range(0, len(PNG), step)):
            s, out = await via("POST", f"/v1/chat/threads/{tid}/attachments/{aid}/chunks",
                               {"index": i, "data_b64": base64.b64encode(PNG[off:off + step]).decode()})
            assert s == 200, out
        s, done = await via("POST", f"/v1/chat/threads/{tid}/attachments/{aid}/complete")
        assert s == 200 and done["kind"] == "image", done
        prov.steps.append(_look(aid))
        s, job = await via("POST", f"/v1/chat/threads/{tid}/turns",
                           {"message": "what is wrong with this?", "file": {"attachment_id": aid}})
        assert s == 202, job
        await ctx.chat.job(job["job_id"]).task
        assert prov.seen[0][0] == PNG
    finally:
        await _close(c, ctx, rec)


async def test_a_big_file_is_taken_and_only_a_nonsense_size_is_refused(tmp_path, monkeypatch):
    """ANY SIZE THE MAC CAN HOLD (files working fully, both directions; "longer videos must be sendable"). A 2 GB declared file is
    taken; only over MAX_ATTACHMENT_BYTES (4 GB) is refused, naming the limit; the free-space check (next test) is the real guard.
    MUTATION A: put the 8 MB limit back -> the 2 GB begin is refused, red.
    MUTATION B: delete the `size > MAX_ATTACHMENT_BYTES` check -> the 5 GB begin is taken, red. MUTATION C: delete the
    `received + len(raw) > size_bytes` check in `add_chunk` -> a lying declared size slips more bytes in, red."""
    monkeypatch.setattr(att.AttachmentStore, "_free_now", lambda self, where: 50 * att.GB)
    c, ctx, rec, h, tid, home = await _client(tmp_path, monkeypatch, Seeing())
    try:
        r = await c.post(f"/v1/chat/threads/{tid}/attachments",
                         json={"name": "timelapse.mov", "size_bytes": 2 * att.GB}, headers=h)
        assert r.status == 201, await r.text()
        assert (await r.json())["max_bytes"] >= 2 * att.GB
        r = await c.post(f"/v1/chat/threads/{tid}/attachments",
                         json={"name": "huge.zip", "size_bytes": 5 * att.GB}, headers=h)
        assert r.status == 413
        body = await r.json()
        assert "4 GB" in body["reason"] and "5.0 GB" in body["reason"], body
        # declares small, then sends more
        r = await c.post(f"/v1/chat/threads/{tid}/attachments", json={"name": "x.png", "size_bytes": 10}, headers=h)
        aid = (await r.json())["attachment_id"]
        r = await c.post(f"/v1/chat/threads/{tid}/attachments/{aid}/chunks",
                         json={"index": 0, "data_b64": base64.b64encode(b"x" * 11).decode()}, headers=h)
        assert r.status == 413
        # one piece over the per-piece cap (the relay's frame is why it is chunked at all)
        r = await c.post(f"/v1/chat/threads/{tid}/attachments", json={"name": "y.png", "size_bytes": 8 * 1024 * 1024}, headers=h)
        aid = (await r.json())["attachment_id"]
        r = await c.post(f"/v1/chat/threads/{tid}/attachments/{aid}/chunks",
                         json={"index": 0, "data_b64": base64.b64encode(b"x" * (att.CHUNK_BYTES + 1)).decode()}, headers=h)
        assert r.status == 413
    finally:
        await _close(c, ctx, rec)


async def test_a_full_disk_refuses_instead_of_filling_it(tmp_path, monkeypatch):
    """MUTATION: delete the `_free_now` check in `begin` -> 201 with 100 MB free, red."""
    monkeypatch.setattr(att.AttachmentStore, "_free_now", lambda self, where: 100 * 1024 * 1024)
    c, ctx, rec, h, tid, home = await _client(tmp_path, monkeypatch, Seeing())
    try:
        r = await c.post(f"/v1/chat/threads/{tid}/attachments", json={"name": "a.png", "size_bytes": 1000}, headers=h)
        assert r.status == 507 and "free space" in (await r.json())["reason"]
    finally:
        await _close(c, ctx, rec)


@pytest.mark.parametrize("name,data,kind,words", [
    ("Dragon manual.pdf", b"%PDF-1.7\n" + bytes(range(256)) * 8, "pdf", "Read tool"),
    ("part.3mf", b"PK\x03\x04\x00\x00" + bytes(range(256)), "model", "3D model"),
    ("bracket.stl", b"solid bracket\nfacet normal 0 0 1\n", "model", "3D model"),
    ("clip.mp4", b"\x00\x00\x00\x18ftypmp42" + bytes(64), "video", "ffmpeg"),
    ("quote.docx", b"PK\x03\x04\x14\x00" + bytes(range(256)), "file", "textutil"),
])
async def test_any_file_is_taken_and_reaches_the_agent_as_a_path_it_can_open(tmp_path, monkeypatch, name, data, kind,
                                                                              words):
    """ANY FILE FROM THE PHONE. A PDF, an STL or 3MF, a video, a Word file: taken, labelled, and handed to the agent on the
    customer's turn as its path ON THIS MAC UNDER ITS OWN NAME (so Read knows a PDF from its extension) with how to open
    it. MUTATION A: put the 415 refusal back in `complete` -> red. MUTATION B: describe the file by `describe` instead
    of `agent_file` in `_chat_attached_file` -> no path, red. MUTATION C: point `named_path` at the `.bin` -> the path
    does not end in the file's name, red."""
    prov = Seeing([lambda: None])
    c, ctx, rec, h, tid, home = await _client(tmp_path, monkeypatch, prov)
    try:
        aid, done = await _direct(c, h, tid, name, data)
        assert done.status == 200, await done.text()
        assert (await done.json())["kind"] == kind
        await _ask(c, ctx, h, tid, aid)
        cust = [t for t in json.loads(prov.prompts[0])["conversation"] if t["role"] == "customer"][0]
        f = cust["payload"]["attached_file"]
        assert f["attachment_id"] == aid and f["kind"] == kind
        from pathlib import Path
        assert Path(f["path"]).name == name and Path(f["path"]).read_bytes() == data
        assert words in f["how_to_open"]
    finally:
        await _close(c, ctx, rec)


async def test_look_at_attachment_points_at_a_pdf_without_reading_it(tmp_path, monkeypatch):
    """A big file is never read into memory by the tool: it says where the file is and how to open it.
    MUTATION: drop the kind check in `_look` -> the PDF goes to vision (`prov.seen`), red."""
    prov = Seeing()
    c, ctx, rec, h, tid, home = await _client(tmp_path, monkeypatch, prov)
    try:
        aid, _ = await _direct(c, h, tid, "sign.pdf", b"%PDF-1.4\n" + bytes(200))
        prov.steps.append(_look(aid))
        await _ask(c, ctx, h, tid, aid)
        assert prov.seen == []
        assert "sign.pdf" in prov.prompts[1] and "Read tool" in prov.prompts[1]
    finally:
        await _close(c, ctx, rec)


async def test_a_huge_picture_is_pointed_at_not_read_whole(tmp_path, monkeypatch):
    """A picture over MAX_LOOK_BYTES is not read into memory or sent through vision; the agent opens it by path.
    MUTATION: drop the size check in `_look` -> the picture goes to vision (`prov.seen`), red."""
    from printerpilot_hub.chat import attachment_tool
    monkeypatch.setattr(attachment_tool, "MAX_LOOK_BYTES", 1000)
    prov = Seeing()
    c, ctx, rec, h, tid, home = await _client(tmp_path, monkeypatch, prov)
    try:
        aid, _ = await _direct(c, h, tid, "panorama.png", PNG[:5000])
        prov.steps.append(_look(aid))
        await _ask(c, ctx, h, tid, aid)
        assert prov.seen == []
        assert "panorama.png" in prov.prompts[1] and "Read tool" in prov.prompts[1]
    finally:
        await _close(c, ctx, rec)


async def test_a_text_file_is_read_as_text(tmp_path, monkeypatch):
    prov = Seeing(vision=False)
    c, ctx, rec, h, tid, home = await _client(tmp_path, monkeypatch, prov)
    try:
        aid, done = await _direct(c, h, tid, "notes.txt", b"layer 3 UNIQUE_NOTE_5521 stringing\n")
        assert (await done.json())["kind"] == "text"
        prov.steps.append(_look(aid))
        await _ask(c, ctx, h, tid, aid)
        assert "UNIQUE_NOTE_5521" in prov.prompts[1]
        assert prov.seen == [], "text is not sent through vision"
    finally:
        await _close(c, ctx, rec)


async def test_a_model_that_cannot_see_says_so_instead_of_guessing(tmp_path, monkeypatch):
    """MUTATION: delete the `capabilities.requires(...)` call in `_look` -> the fake would be asked anyway, red."""
    prov = Seeing(vision=False)
    c, ctx, rec, h, tid, home = await _client(tmp_path, monkeypatch, prov)
    try:
        aid, _ = await _direct(c, h, tid, "bed.png", PNG[:5000])
        prov.steps.append(_look(aid))
        await _ask(c, ctx, h, tid, aid)
        assert prov.seen == []
        assert "cannot read photos" in prov.prompts[1]
    finally:
        await _close(c, ctx, rec)


async def test_an_attachment_belongs_to_its_own_conversation(tmp_path, monkeypatch):
    """MUTATION: have `describe` ignore thread_id (use a fixed folder) -> the second thread can use it, red."""
    c, ctx, rec, h, tid, home = await _client(tmp_path, monkeypatch, Seeing())
    try:
        aid, _ = await _direct(c, h, tid, "bed.png", PNG[:5000])
        other = (await (await c.post("/v1/chat/threads", headers=h)).json())["thread_id"]
        r = await c.post(f"/v1/chat/threads/{other}/turns", json={"message": "x", "file": {"attachment_id": aid}}, headers=h)
        assert r.status == 404
        r = await c.post(f"/v1/chat/threads/{tid}/turns", json={"message": "x", "file": {"attachment_id": "../../etc"}}, headers=h)
        assert r.status == 404
    finally:
        await _close(c, ctx, rec)


async def test_deleting_the_conversation_deletes_the_photos(tmp_path, monkeypatch):
    """The customer is promised the photo stays on this Mac for that conversation.
    MUTATION: remove the `delete_thread` call in `chat_thread_delete` -> the folder survives, red."""
    c, ctx, rec, h, tid, home = await _client(tmp_path, monkeypatch, Seeing())
    try:
        await _direct(c, h, tid, "bed.png", PNG[:5000])
        d = paths.data_dir() / "chat_attachments" / tid
        assert any(d.iterdir())
        assert (await c.delete(f"/v1/chat/threads/{tid}", headers=h)).status == 200
        assert not d.exists()
    finally:
        await _close(c, ctx, rec)


async def test_the_promise_is_returned_and_stored_data_is_not_browsable(tmp_path, monkeypatch):
    """The words match what the code does: stored under the hub's data folder, which the file browser refuses."""
    c, ctx, rec, h, tid, home = await _client(tmp_path, monkeypatch, Seeing())
    try:
        r = await c.post(f"/v1/chat/threads/{tid}/attachments", json={"name": "a.png", "size_bytes": 10}, headers=h)
        body = await r.json()
        assert body["promise"] == att.ATTACHMENT_PROMISE and "stays on this Mac" in body["promise"]
        from printerpilot_hub.filebrowse import FileBrowseError
        import pytest
        with pytest.raises(FileBrowseError):
            ctx.files.resolve(str(paths.data_dir() / "chat_attachments" / tid / f"{body['attachment_id']}.part"))
    finally:
        await _close(c, ctx, rec)


async def test_a_retried_chunk_is_not_written_twice(tmp_path, monkeypatch):
    """The relay re-sends a request whose answer was lost. MUTATION: delete the `index < chunks` branch -> the bytes double, red."""
    c, ctx, rec, h, tid, home = await _client(tmp_path, monkeypatch, Seeing())
    try:
        r = await c.post(f"/v1/chat/threads/{tid}/attachments", json={"name": "a.txt", "size_bytes": 6}, headers=h)
        aid = (await r.json())["attachment_id"]
        piece = {"index": 0, "data_b64": base64.b64encode(b"abc").decode()}
        for _ in range(2):
            assert (await c.post(f"/v1/chat/threads/{tid}/attachments/{aid}/chunks", json=piece, headers=h)).status == 200
        await c.post(f"/v1/chat/threads/{tid}/attachments/{aid}/chunks",
                     json={"index": 1, "data_b64": base64.b64encode(b"def").decode()}, headers=h)
        done = await c.post(f"/v1/chat/threads/{tid}/attachments/{aid}/complete", headers=h)
        assert done.status == 200
        _, raw = att.AttachmentStore().read_bytes(tid, aid)
        assert raw == b"abcdef"
    finally:
        await _close(c, ctx, rec)


def test_the_phone_shows_the_same_promise_the_hub_makes():
    """The sentence under the attachment on the phone is a promise about the hub. A copy that drifted would be a false one.
    MUTATION: change one word of `ChatAttachmentLimits.promise` in HubModelsAsk.swift -> red."""
    from pathlib import Path
    swift = (Path(__file__).resolve().parents[2] / "PrinterPilot" / "Hub" / "HubModelsAsk.swift").read_text()
    assert f'static let promise = "{att.ATTACHMENT_PROMISE}"' in swift


def test_the_phone_and_hub_agree_on_the_limit_and_the_piece_size():
    """MUTATION: change `maxBytes` or `chunkBytes` in HubModelsAsk.swift without the hub -> red."""
    from pathlib import Path
    swift = (Path(__file__).resolve().parents[2] / "PrinterPilot" / "Hub" / "HubModelsAsk.swift").read_text()
    assert f"static let maxBytes = {att.MAX_ATTACHMENT_BYTES // att.MB} * mb" in swift
    assert f"static let chunkBytes = {att.CHUNK_BYTES // 1024} * 1024" in swift


def test_the_old_refusal_is_gone_from_the_app():
    """The composer used to say photos and files from the phone 'can't be sent'. It no longer is true.
    MUTATION: put the sentence back anywhere under PrinterPilot/ -> red."""
    from pathlib import Path
    root = Path(__file__).resolve().parents[2] / "PrinterPilot"
    hits = [str(p) for p in root.rglob("*.swift") if "can't be sent to the assistant" in p.read_text()]
    assert hits == []
