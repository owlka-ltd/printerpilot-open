"""A long chat thread must reach the phone over the relay WHOLE.

The relay refuses any answer over ~1 MiB sealed (`relay_client.MAX_FRAME_BYTES`) and the hub answers 413 instead. A thread
only grows, and one tool result can be 200 KB (`printer_tools.MAX_TEXT_BYTES`), so a long session gets there: measured by
sealing real threads, about four maximum-size file reads, or about forty 20 KB tool results, is enough. The fix is the
recording index's: walk it in pages and join them. These tests pin that the pages are each small enough for the relay, that
joined they are EXACTLY the full thread, and that the default answer is unchanged."""
import base64
import re
import json
import random
from pathlib import Path
import time

import pytest
from aiohttp.test_utils import TestClient, TestServer
from cryptography.hazmat.primitives import serialization as S
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey

from printerpilot_hub import relay_client
from printerpilot_hub.audit import AuditLog
from printerpilot_hub.auth import TokenStore
from printerpilot_hub.camera import CameraHub
from printerpilot_hub.chat.facts import Observation
from printerpilot_hub.chat.thread import PAGE_BYTES, ROLE_ASSISTANT, ROLE_CUSTOMER, ROLE_TOOL, Thread
from printerpilot_hub.credentials import MemoryStore
from printerpilot_hub.executor import Executor
from printerpilot_hub.manager import Manager
from printerpilot_hub.recorder import RecordingStore
from printerpilot_hub.relay_crypto import seal
from printerpilot_hub.server import Context, build_app

from fakes import ManagedFake

_A, _B = X25519PrivateKey.generate(), X25519PrivateKey.generate()
_B_PUB = base64.b64encode(_B.public_key().public_bytes(S.Encoding.Raw, S.PublicFormat.Raw)).decode()


def sealed_size(body) -> int:
    """What the relay sees for an answer: the real envelope, sealed with real keys."""
    frame = {"k": "res", "id": "abcdefghijkl", "status": 200, "body": body}
    nonce, ct = seal(json.dumps(frame, separators=(",", ":")).encode(), _A, _B_PUB)
    env = {"type": "envelope", "to": "x" * 43, "nonce_b64": nonce, "ciphertext_b64": ct}
    return len(json.dumps(env, separators=(",", ":")).encode())


def long_thread(reads: int = 6, read_chars: int = 200_000, chatter: int = 40) -> Thread:
    rnd = random.Random(7)
    t = Thread("t1", 0.0, 0.0)
    for i in range(reads + chatter):
        t.say(ROLE_CUSTOMER, f"question {i}: why is the print slower than the slicer estimate?")
        text = "".join(f"stepper_{rnd.randint(0, 99)}: {rnd.random():.6f}\n" for _ in range(read_chars // 20))[:read_chars]
        big = i < reads
        t.say(ROLE_TOOL, "read the config", tool="read_file",
              payload={"ok": True, "message": "read it", "data": {"text": text if big else "step_pin: PB5"}})
        t.record([Observation(f"o{i}_{k}", "speed factor", rnd.random(), "sampled twice", 0.0, 120.0) for k in range(3)])
        t.say(ROLE_ASSISTANT, f"answer {i}: the speed factor was exhausted, then it was not thermal.")
    return t


def walk(fetch):
    """Join pages the way a caller does: ask again from where the last one said, until both cursors are null."""
    turns, measured, pages = [], [], 0
    frm, mfrm = 0, 0
    while True:
        p = fetch(frm, mfrm)
        pages += 1
        turns += p["transcript"]
        measured += p["measured"]
        if p["next_from"] is None and p["next_measured_from"] is None:
            return turns, measured, pages, p
        frm = p["next_from"] if p["next_from"] is not None else p["from"] + len(p["transcript"])
        mfrm = p["next_measured_from"] if p["next_measured_from"] is not None else p["measured_from"] + len(p["measured"])
        assert pages < 500, "the walk is not advancing"


def test_a_long_thread_really_is_over_the_relays_limit_in_one_answer():
    """The premise, measured with real sealing: if this stops being true the paging is solving nothing."""
    t = long_thread()
    assert sealed_size(t.to_dict(full=True)) > relay_client.MAX_FRAME_BYTES * 1.5


def test_every_page_fits_the_relay_and_the_pages_joined_are_exactly_the_whole_thread():
    """MUTATION: have `Thread.page` stop after `budget` bytes WITHOUT carrying the cursor (drop `next_from`) and the join
    loses the older half: the assertion on the turns fails. That is the message vanishing by network."""
    t = long_thread()
    full = t.to_dict(full=True)
    turns, measured, pages, last = walk(lambda f, m: t.page(f, m))
    assert pages >= 3
    assert turns == full["transcript"], "every turn, in order, none thinned"
    assert measured == full["measured"], "every measurement too"
    assert last["transcript_total"] == len(t.turns) and last["measured_total"] == len(t.observations)
    frm, mfrm = 0, 0
    while True:
        p = t.page(frm, mfrm)
        assert sealed_size(p) <= relay_client.MAX_FRAME_BYTES, "a page the relay would refuse"
        if p["next_from"] is None and p["next_measured_from"] is None:
            break
        frm = p["next_from"] if p["next_from"] is not None else p["from"] + len(p["transcript"])
        mfrm = p["next_measured_from"] if p["next_measured_from"] is not None else p["measured_from"] + len(p["measured"])


def test_one_huge_turn_still_goes_out_on_its_own_instead_of_wedging_the_walk():
    t = Thread("t2", 0.0, 0.0)
    t.say(ROLE_TOOL, "x", tool="read_file", payload={"data": {"text": "y" * (PAGE_BYTES + 10)}})
    t.say(ROLE_ASSISTANT, "after")
    p = t.page(0, 0)
    assert len(p["transcript"]) == 1 and p["next_from"] == 1
    p2 = t.page(1, 0)
    assert [x["text"] for x in p2["transcript"]] == ["after"] and p2["next_from"] is None


def test_a_short_thread_is_one_page_with_no_cursor():
    t = long_thread(reads=0, chatter=3)
    p = t.page(0, 0)
    assert p["next_from"] is None and p["next_measured_from"] is None
    assert p["transcript"] == t.to_dict(full=True)["transcript"]


async def _client():
    rec = RecordingStore(min_free_bytes=1)
    mgr = Manager(MemoryStore(), store=rec, driver_factory=lambda fam: ManagedFake)
    ctx = Context(manager=mgr, executor=Executor(mgr.get_driver, AuditLog()), cameras=CameraHub(mgr.driver_for_camera),
                  store=rec, tokens=TokenStore(), started=time.time())
    token = ctx.tokens.create("test")
    c = TestClient(TestServer(build_app(ctx)))
    await c.start_server()
    return c, ctx, {"Authorization": f"Bearer {token}"}, rec


async def test_the_route_walks_a_long_thread_whole_and_the_default_answer_is_unchanged():
    c, ctx, h, rec = await _client()
    try:
        tid = (await (await c.post("/v1/chat/threads", headers=h)).json())["thread_id"]
        t = ctx.chat.threads.get(tid)
        src = long_thread()
        t.turns, t.observations = src.turns, src.observations
        assert ctx.chat.threads.save(t)
        full = await (await c.get(f"/v1/chat/threads/{tid}", headers=h)).json()
        assert len(full["transcript"]) == len(src.turns) and "next_from" not in full      # as it always was (LAN)
        turns, measured, pages = [], [], 0
        frm, mfrm = 0, 0
        while True:
            p = await (await c.get(f"/v1/chat/threads/{tid}?paged=1&from={frm}&measured_from={mfrm}", headers=h)).json()
            pages += 1
            assert sealed_size(p) <= relay_client.MAX_FRAME_BYTES
            turns += p["transcript"]
            measured += p["measured"]
            if p["next_from"] is None and p["next_measured_from"] is None:
                break
            frm = p["next_from"] if p["next_from"] is not None else p["from"] + len(p["transcript"])
            mfrm = p["next_measured_from"] if p["next_measured_from"] is not None else p["measured_from"] + len(p["measured"])
        assert pages >= 3 and turns == full["transcript"] and measured == full["measured"]
        for bad in ("from=-1", "from=x", "measured_from=-2"):
            r = await c.get(f"/v1/chat/threads/{tid}?paged=1&{bad}", headers=h)
            assert r.status == 400
    finally:
        await ctx.cameras.close()
        await c.close()
        rec.close()


THREAD_ROUTE = "/v1/chat/threads/"


def _strip_interpolations(lit: str) -> str:
    """A Swift string literal's text with every ``\\( ... )`` interpolation removed (parentheses balanced)."""
    out, i = [], 0
    while i < len(lit):
        if lit.startswith("\\(", i):
            depth, i = 1, i + 2
            while i < len(lit) and depth:
                depth += {"(": 1, ")": -1}.get(lit[i], 0)
                i += 1
            continue
        out.append(lit[i])
        i += 1
    return "".join(out)


def thread_reads(code: str) -> list[tuple[int, str]]:
    """Every line that READS one chat thread: a string literal naming ``/v1/chat/threads/<id>`` with nothing after the id
    but a query, on a line that is not a DELETE or PATCH (a write never returns a transcript). ``(line number, line)``."""
    found = []
    for n, ln in enumerate(code.splitlines(), 1):
        if ln.lstrip().startswith("//"):
            continue
        for lit in re.findall(r'"((?:[^"\\]|\\.)*)"', ln):
            if THREAD_ROUTE not in lit:
                continue
            tail = _strip_interpolations(lit.split(THREAD_ROUTE, 1)[1]).split("?", 1)[0]
            if tail == "" and '"DELETE"' not in ln and '"PATCH"' not in ln:
                found.append((n, ln.strip()))
    return found


def unpaged_thread_reads(files) -> list[str]:
    """A thread read is paged when ``paged=1`` is in the code right around it (eight lines either side, comments not
    counted): the query it is built from (``let q = Self.threadQuery(...)``; the app's ``ChatThreadPaging.path`` beside its
    ``query``), or a helper named there that the same file defines with ``paged=1`` in it."""
    bad = []
    for f, text in files:
        lines = text.splitlines()
        for n, ln in thread_reads(text):
            near = "\n".join(x for x in lines[max(0, n - 9):n + 8] if not x.lstrip().startswith("//"))  # a comment pages nothing
            helpers = re.findall(r"\b([a-z][A-Za-z]*Query)\b", near)
            ok = "paged=1" in near or any(re.search(rf"func {h}\b[^\n]*\n?[^\n]*paged=1", text) for h in helpers)
            if not ok:
                bad.append(f"{f}:{n}: {ln}")
    return bad


def _swift_sources():
    root = Path(__file__).resolve().parents[2]
    for base in (root / "PrinterPilot", root / "ios" / "ClaudeTabUI" / "Sources"):
        for f in sorted(base.rglob("*.swift")):
            yield str(f.relative_to(root)), f.read_text(encoding="utf-8", errors="replace")


def test_no_phone_code_reads_a_chat_thread_without_paging():
    """THE REQUIREMENT, WHERE THE NEXT PERSON HITS IT. Over the relay an answer over ~1 MiB sealed is refused, so every phone
    read of a thread asks with ``paged=1`` and walks ``next_from``. for some time the phone's chat is the shared ClaudeTabUI
    package (``ChatAPI.thread`` builds ``?paged=1&from=<n>`` with ``threadQuery``), so the package's sources are scanned as
    well as the app's. Reads are found per LINE (a literal naming ``/v1/chat/threads/<id>`` with no sub-route), so the
    thread's writes (POST turns/stop/attachments, DELETE, PATCH) are not mistaken for reads, and a file that pages one read
    cannot hide an unpaged second one.
    KNOWN LIMIT (accident-level, not evasion-proof): a path assembled from pieces across lines is not seen.
    MUTATION: make ``ChatAPI.threadQuery`` return ``""`` (and drop its ``paged=1``), or restore the old
    ``(from ?? 0) > 0 ? "?from=..." : ""`` in ``API.swift``, and this fails."""
    files = list(_swift_sources())
    assert any(f.endswith("ClaudeTabCore/API.swift") for f, _ in files), "the shared package must be scanned"
    assert sum(len(thread_reads(t)) for _, t in files) >= 1, "the scan finds the phone's thread read at all"
    bad = unpaged_thread_reads(files)
    assert not bad, f"reads a chat thread without paging (the relay refuses a long one): {bad}"


def test_the_paging_scan_tells_reads_from_writes_and_catches_an_unpaged_read():
    """The scan itself, so a loosening is caught here and not by a green run."""
    unpaged = 'func thread(_ id: String) async throws -> D {\n  try await get("/v1/chat/threads/\\(Self.seg(id))")\n}\n'
    assert unpaged_thread_reads([("A.swift", unpaged)]) == ['A.swift:2: try await get("/v1/chat/threads/\\(Self.seg(id))")']
    old = ('let q = (from ?? 0) > 0 ? "?from=\\(from!)" : ""\n'
           'return try get("/v1/chat/threads/\\(Self.seg(id))\\(q)")\n')
    assert unpaged_thread_reads([("B.swift", old)]), "the old ClaudeTabCore read (paged only after the first page) is caught"
    paged = ('func thread(_ id: String, from: Int?) {\n  let q = Self.threadQuery(from: from)\n'
             '  get("/v1/chat/threads/\\(Self.seg(id))\\(q)")\n}\n'
             'static func threadQuery(from: Int?) -> String { "?paged=1&from=\\(max(0, from ?? 0))" }\n')
    assert unpaged_thread_reads([("C.swift", paged)]) == []
    writes = ('send("DELETE", "/v1/chat/threads/\\(Self.seg(id))", json: nil)\n'
              'send("PATCH", "/v1/chat/threads/\\(Self.seg(id))", json: j)\n'
              'askPost("/v1/chat/threads/\\(thread)/stop", [:])\n'
              'post("/v1/chat/threads/\\(Self.seg(id))/turns", b)\n'
              '/// `GET /v1/chat/threads/{id}` is the whole transcript\n')
    assert thread_reads(writes) == []


