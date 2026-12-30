"""The agent can SHOW the person a picture or file in the phone chat (claude_tab ``show_file``).

The agent in PrinterPilot's and another app's chats must be able to show a render, a PDF or a sliced-plate preview inline on the
phone, as the reference app's agents can since the desktop app #1208. Before this the engine had no Mac-to-phone path: an agent
could only say a path the person cannot open.

Pinned here: the tool is offered exactly where the product has an attachment store; a picture is posted as the assistant
message's ``images`` and anything else as ``files``; the bytes are read back, whole, through the same ``read_chunk`` the
routes serve (which used to refuse anything but a picture); folders, credentials and oversize files are refused in plain
words and nothing is posted; a shown file never counts against the person's own upload limit; and the system prompt tells
the agent to use it.
"""
from __future__ import annotations

import base64
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from claude_tab import attachments as A, mcp as tab_mcp
from claude_tab.thread import ROLE_ASSISTANT, ROLE_CUSTOMER, Thread

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
PDF = b"%PDF-1.4\n" + bytes(range(256)) * 40


class _Reg:
    def describe(self):
        return []


class AppMcp(tab_mcp.SessionMcp):
    product = "PrinterPilot"
    person = "Alex"
    server_name = "pp"


def setup(tmp_path, store=True):
    t = Thread("thr-1", time.time(), time.time())
    t.say(ROLE_CUSTOMER, "show me the plate", payload={})
    st = A.AttachmentStore(tmp_path / "att", free_bytes=lambda: 10**12) if store else None
    ctx = SimpleNamespace(attachments=st)
    saved = []
    m = AppMcp(_Reg(), ctx, t, SimpleNamespace(steps=[], note=""), lambda th: saved.append(len(th.turns)))
    return m, t, st, saved


def read_back(st, tid, aid):
    out, off = b"", 0
    while True:
        piece = st.read_chunk(tid, aid, off, A.CHUNK_BYTES)
        raw = base64.b64decode(piece["data_b64"])
        out += raw
        off += len(raw)
        if piece["done"]:
            return out, piece


def test_offered_only_where_there_is_a_store_and_the_prompt_says_to_use_it(tmp_path):
    m, *_ = setup(tmp_path)
    assert "show_file" in [t["name"] for t in m.tools()]
    note = m.show_file_note()
    assert "mcp__pp__show_file" in note and "markdown image" in note and "`open`" in note
    bare, *_ = setup(tmp_path, store=False)
    assert "show_file" not in [t["name"] for t in bare.tools()]
    assert bare.show_file_note() == ""


def test_the_full_system_prompt_carries_the_note(tmp_path):
    from claude_tab.session import ClaudeSession
    m, *_ = setup(tmp_path)
    s = ClaudeSession.__new__(ClaudeSession)
    s.base_system, s.mcp = "BASE", m
    assert "mcp__pp__show_file" in s.full_system_prompt()


async def test_a_picture_is_posted_inline_and_reads_back_whole(tmp_path):
    m, t, st, saved = setup(tmp_path)
    src = tmp_path / "render.png"
    src.write_bytes(PNG)
    res = await m.call("show_file", {"path": str(src), "caption": "The dragon, rendered"})
    assert not res["isError"], res
    turn = t.turns[-1]
    assert turn.role == ROLE_ASSISTANT and turn.text == "The dragon, rendered"
    assert turn.payload["kind"] == "shown_file" and turn.payload["files"] == []
    (img,) = turn.payload["images"]
    assert img["kind"] == "image" and img["name"] == "render.png" and img["size_bytes"] == len(PNG)
    assert read_back(st, "thr-1", img["attachment_id"])[0] == PNG
    assert saved, "the conversation was not saved, so the phone would never see it"


async def test_a_pdf_is_a_file_and_is_served_back_though_it_is_not_a_picture(tmp_path):
    m, t, st, _ = setup(tmp_path)
    src = tmp_path / "Wyverns and Eggs sign.pdf"
    src.write_bytes(PDF)
    res = await m.call("show_file", {"path": str(src)})
    assert not res["isError"], res
    p = t.turns[-1].payload
    assert p["images"] == []
    (f,) = p["files"]
    assert f["kind"] == "file" and f["name"] == "Wyverns and Eggs sign.pdf"
    assert t.turns[-1].text == "Wyverns and Eggs sign.pdf"
    data, last = read_back(st, "thr-1", f["attachment_id"])
    assert data == PDF and last["kind"] == "file"
    src.unlink()                                         # the copy is the phone's: the original may go
    assert read_back(st, "thr-1", f["attachment_id"])[0] == PDF


@pytest.mark.parametrize("make,exists,words", [
    (lambda d: d, False, "folder"),
    (lambda d: d / "nope.png", False, "no file"),
    (lambda d: (d / ".ssh").mkdir() or (d / ".ssh" / "id_ed25519"), True, "credentials"),
    (lambda d: d / "credentials.json", True, "credentials"),
    (lambda d: d / "api_token.txt", True, "credentials"),
])
async def test_refused_in_words_and_nothing_posted(tmp_path, make, exists, words):
    m, t, st, _ = setup(tmp_path)
    p = make(tmp_path)
    if exists:
        p.write_bytes(b"x")
    before = len(t.turns)
    res = await m.call("show_file", {"path": str(p)})
    assert res["isError"] and words in res["content"][0]["text"]
    assert len(t.turns) == before


async def test_a_relative_path_and_an_oversize_file_are_refused(tmp_path, monkeypatch):
    m, t, *_ = setup(tmp_path)
    res = await m.call("show_file", {"path": "render.png"})
    assert res["isError"] and "full path" in res["content"][0]["text"]
    monkeypatch.setattr(A, "MAX_SHOWN_BYTES", 10)
    big = tmp_path / "big.pdf"
    big.write_bytes(PDF)
    res = await m.call("show_file", {"path": str(big)})
    assert res["isError"] and "MB" in res["content"][0]["text"]
    assert t.turns[-1].role == ROLE_CUSTOMER


def test_innocent_names_are_not_taken_for_secrets():
    for ok in ("secret-robot.pdf", "Keynote talk.key", "token-ring.png", "plate_1.png"):
        assert not tab_mcp.looks_secret(Path("/tmp") / ok), ok


async def test_shown_files_never_use_up_the_persons_own_uploads(tmp_path):
    m, t, st, _ = setup(tmp_path)
    src = tmp_path / "p.png"
    src.write_bytes(PNG)
    for _ in range(A.MAX_ATTACHMENTS_PER_THREAD + 2):
        assert not (await m.call("show_file", {"path": str(src)}))["isError"]
    assert st.begin("thr-1", "photo.jpg", 100)["attachment_id"]
