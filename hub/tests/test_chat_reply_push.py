"""The reply-ready push (``claude_tab.reply_alert``): ONE implementation in the shared
engine, used by PrinterPilot (which had none) and another app (which had its own ``on_finished``). Every test names
the mutation that turns it red."""
import asyncio
import time

from aiohttp.test_utils import TestClient, TestServer

from claude_tab import reply_alert as R
from claude_tab import service as V
from printerpilot_hub.audit import AuditLog
from printerpilot_hub.auth import TokenStore
from printerpilot_hub.camera import CameraHub
from printerpilot_hub.credentials import MemoryStore
from printerpilot_hub.executor import Executor
from printerpilot_hub.manager import Manager
from printerpilot_hub.recorder import RecordingStore
from printerpilot_hub.server import Context, build_app

from fakes import ManagedFake


# ---------------------------------------------------------------- the decision (pure), the reference app's four transitions plus "looking"
def test_the_step_table():
    """MUTATION: drop the ``unread`` branch -> a second reply buzzes again, red. Drop the ``looking`` branch -> a reply on
    screen buzzes, red. Set unread when disabled -> the first reply after switching on is eaten, red."""
    now = 10_000.0
    assert R.step(None, None, True, now) == (True, True), "up to date, a reply: push once"
    assert R.step(now - 5, None, True, now) == (False, True), "a second reply before they come back: no push"
    assert R.step(None, now - 3, True, now) == (False, False), "on their screen: no push"
    assert R.step(None, now - R.LOOKING_S - 1, True, now) == (True, True), "looked a while ago: they have gone"
    assert R.step(None, None, False, now) == (False, False), "setting off: no push, nothing left behind"
    assert R.step(now - R.UNREAD_MAX_S - 1, None, True, now) == (True, True), "an old unanswered push lapses"


class Clock:
    def __init__(self):
        self.t = 50_000.0

    def __call__(self):
        return self.t


def _alerts(wants=None):
    sent, clock = [], Clock()
    a = R.ReplyAlerts(lambda *args: sent.append(args), wants=wants, title="App", clock=clock)
    return a, sent, clock


def test_one_push_per_unread_state_and_coming_back_clears_it():
    """The reference app's dedupe, per person. MUTATION: drop ``self._unread.pop`` from ``seen`` -> no second push
    after they came back, red."""
    a, sent, clock = _alerts()
    a._run("Alex", "t1", "first", None)
    a._run("Alex", "t2", "second, another tab", None)
    assert [s[3] for s in sent] == ["first"]
    a._run("Robin", "t3", "hers", None)
    assert [s[0] for s in sent] == ["Alex", "Robin"], "each person has their own unread state"
    clock.t += 60
    a.seen("Alex")                                       # he opened the chat list
    a._run("Alex", "t2", "third", None)
    assert [s[3] for s in sent] == ["first", "hers", "third"]


def test_no_push_while_they_are_looking_at_that_conversation():
    """MUTATION: key ``_looked`` by person only -> looking at t2 silences t1, red. Ignore ``_looked`` -> red."""
    a, sent, clock = _alerts()
    a.seen("Alex", "t1")
    clock.t += 3
    a._run("Alex", "t1", "on screen", None)
    a._run("Alex", "t2", "a different tab", None)
    assert [s[2:] for s in sent] == [("App", "a different tab")]
    assert sent[0][1] == "t2"


def test_their_setting_off_sends_nothing_and_leaves_nothing_behind():
    """The reference app's property 2. MUTATION: set unread before reading the setting -> the reply after switching on is
    eaten, red."""
    on = {"Alex": False}
    a, sent, _ = _alerts(wants=lambda who: on[who])
    a._run("Alex", "t1", "while off", None)
    on["Alex"] = True
    a._run("Alex", "t1", "after switching on", None)
    assert [s[3] for s in sent] == ["after switching on"]


def test_an_unreadable_setting_still_tells_them():
    a, sent, _ = _alerts(wants=lambda who: 1 / 0)
    a._run("Alex", "t1", "x", None)
    assert len(sent) == 1


def test_a_failing_sender_never_raises():
    a = R.ReplyAlerts(lambda *args: 1 / 0)
    a._run("Alex", "t1", "x", None)                      # logged, not raised


async def test_an_async_sender_runs_on_the_products_loop():
    """PrinterPilot's sender is a coroutine on the hub's loop. MUTATION: call it without awaiting -> nothing sent, red."""
    got = []

    async def send(who, tid, title, body):
        got.append((who, tid, body))
    a = R.ReplyAlerts(send)
    a.finished("Alex", "t1", "   a\n\nlong   reply  ")
    for _ in range(200):
        if got:
            break
        await asyncio.sleep(0.01)
    assert got == [("Alex", "t1", "a long reply")]


# ---------------------------------------------------------------- through the engine's TabService
class _Svc(V.TabService):
    def __init__(self, tmp_path):
        from claude_tab.thread import ThreadStore
        super().__init__(lambda: None, ThreadStore(tmp_path / "threads"))


def _finish(svc, thread, who="", state=V.DONE, text="the answer"):
    job = V.ChatJob(id="j" + str(time.time_ns()), thread_id=thread.id, created=time.time(), who=who)
    from claude_tab.session import _NoObserver
    svc._finish(job, thread, _NoObserver(), state, {"kind": V.ANSWER, "text": text} if state != V.NEEDS_ANSWER
                else {"kind": V.QUESTION, "question": text})


def test_every_ending_pushes_the_person_who_asked(tmp_path):
    """MUTATION: drop ``_alert_reply`` from ``_finish`` -> nothing, red. Push the owner whoever asked -> red."""
    svc, calls = _Svc(tmp_path), []
    svc.reply_alerts = type("A", (), {"finished": lambda self, who, tid, text: calls.append((who, tid, text)),
                                      "seen": lambda self, *a: None})()
    t = svc.threads.create()
    _finish(svc, t, who="Robin", text="hers")
    _finish(svc, t, state=V.NEEDS_ANSWER, text="which printer?")
    assert calls == [("Robin", t.id, "hers"), ("the owner", t.id, "which printer?")]
    assert svc.threads.get(t.id).turns[-1].text == "which printer?", "the reply is saved first"


def test_a_scratch_conversation_never_buzzes_a_phone(tmp_path):
    """A live proof's conversation (``pair-app --scratch``). MUTATION: drop the scratch check -> a push, red."""
    svc, calls = _Svc(tmp_path), []
    svc.reply_alerts = type("A", (), {"finished": lambda self, *a: calls.append(a)})()
    t = svc.threads.create()
    t.scratch = True
    _finish(svc, t)
    assert calls == []


# ---------------------------------------------------------------- PrinterPilot, end to end through the routes
class Waits:
    def __init__(self, gate):
        self.gate = gate

    async def complete_json(self, *a, **k):
        await self.gate.wait()
        return {"note": "", "tool_calls": [], "question": None, "answer": {"text": "The bed is level.", "findings": []}}


class RecordingSender:
    def __init__(self):
        self.sent = []

    async def send(self, **kw):
        self.sent.append(kw)
        return []


async def _hub(monkeypatch, gate):
    creds = MemoryStore()
    rec = RecordingStore(min_free_bytes=1)
    mgr = Manager(creds, store=rec, driver_factory=lambda fam: ManagedFake)
    ctx = Context(manager=mgr, executor=Executor(mgr.get_driver, AuditLog()), cameras=CameraHub(mgr.driver_for_camera),
                  store=rec, tokens=TokenStore(), started=time.time())
    ctx.notices = type("N", (), {"sender": RecordingSender()})()
    token = ctx.tokens.create("test")
    c = TestClient(TestServer(build_app(ctx)))
    await c.start_server()

    async def ready():
        return Waits(gate), None
    monkeypatch.setattr("printerpilot_hub.server._ask_provider", lambda _r: ready())
    return ctx, c, rec, {"Authorization": f"Bearer {token}"}


async def _until(pred, s=3.0):
    end = time.time() + s
    while time.time() < end and not pred():
        await asyncio.sleep(0.01)


async def test_printerpilot_pushes_a_reply_that_finished_with_the_app_closed(monkeypatch):
    """The gap this closes: PrinterPilot sent no reply push at all. MUTATION: drop ``reply_alerts`` in ``server._chat``
    -> nothing sent, red. Send a different event -> the tap opens nothing on the phone (``NotificationTap.chatEvents``)."""
    gate = asyncio.Event()
    ctx, c, rec, h = await _hub(monkeypatch, gate)
    try:
        tid = (await (await c.post("/v1/chat/threads", headers=h)).json())["thread_id"]
        job_id = (await (await c.post(f"/v1/chat/threads/{tid}/turns", json={"message": "level?"}, headers=h)).json())["job_id"]
        ctx.chat.reply_alerts.clock = lambda: time.time() + R.LOOKING_S + 1   # the phone went away after sending
        gate.set()
        await _until(lambda: ctx.chat.jobs[job_id].state == V.DONE)
        await _until(lambda: ctx.notices.sender.sent)
        assert ctx.notices.sender.sent == [{"event": "chat_reply", "title": "PrinterPilot", "body": "The bed is level.",
                                            "data": {"thread_id": tid}, "collapse_id": f"chat:{tid}"}]
    finally:
        gate.set()
        await ctx.cameras.close()
        await c.close()
        rec.close()


async def test_printerpilot_does_not_push_a_reply_he_is_watching(monkeypatch):
    """The phone reads the job and the thread while the conversation is open. MUTATION: drop ``seen`` from
    ``chat_job`` and ``chat_thread_get`` -> a push for a reply on screen, red."""
    gate = asyncio.Event()
    ctx, c, rec, h = await _hub(monkeypatch, gate)
    try:
        tid = (await (await c.post("/v1/chat/threads", headers=h)).json())["thread_id"]
        job_id = (await (await c.post(f"/v1/chat/threads/{tid}/turns", json={"message": "level?"}, headers=h)).json())["job_id"]
        await c.get(f"/v1/chat/jobs/{job_id}", headers=h)        # the open conversation polling
        gate.set()
        await _until(lambda: ctx.chat.jobs[job_id].state == V.DONE)
        await asyncio.sleep(0.3)
        assert ctx.notices.sender.sent == []
    finally:
        gate.set()
        await ctx.cameras.close()
        await c.close()
        rec.close()


# ---------------------------------------------------------------- review NITs on #456
def test_a_resume_turn_after_an_approved_card_is_the_owners_reply(tmp_path):
    """A resume turn has ``who == "Owlka"``. MUTATION: drop the OWLKA_ASKER mapping in ``reply_person`` -> the push goes
    to "Owlka" (no phone, its own unread state, ignores that the user is looking), red."""
    svc, calls = _Svc(tmp_path), []
    svc.reply_alerts = type("A", (), {"finished": lambda self, who, tid, text: calls.append(who)})()
    t = svc.threads.create()
    job = V.ChatJob(id="j-resume", thread_id=t.id, created=time.time(), who=V.OWLKA_ASKER)
    from claude_tab.session import _NoObserver
    svc._finish(job, t, _NoObserver(), V.DONE, {"kind": V.ANSWER, "text": "ran it"})
    assert calls == ["the owner"]
    t.owner = "Robin"
    job2 = V.ChatJob(id="j-resume2", thread_id=t.id, created=time.time(), who=V.OWLKA_ASKER)
    svc._finish(job2, t, _NoObserver(), V.DONE, {"kind": V.ANSWER, "text": "ran it"})
    assert calls == ["the owner", "Robin"], "a Sample App tab's resume reply is its owner's"


def test_old_reads_are_dropped_as_they_stop_mattering():
    """MUTATION: drop the prune in ``decide`` -> every conversation ever opened stays in ``_looked``, red."""
    a, sent, clock = _alerts()
    for i in range(50):
        a.seen("Alex", f"t{i}")
    clock.t += R.LOOKING_S + 1
    a.seen("Alex", "fresh")
    a._run("Alex", "fresh", "x", None)
    assert set(a._looked) == {("Alex", "fresh")}
    assert sent == [], "the fresh one is still on screen"


def test_printerpilots_reply_push_is_always_on():
    """§9 says PrinterPilot's reply push has no switch of its own. MUTATION: map ``chat_reply`` to a print toggle -> red, and
    the doc would then be wrong."""
    from printerpilot_hub import state as S
    assert "chat_reply" not in S.EVENT_TO_PREF


async def test_a_scratch_caller_polling_is_not_the_owner_looking(monkeypatch):
    """A live proof's token polls jobs too. MUTATION: drop the SCRATCH check in ``server._seen`` -> the proof's reads mark
    the conversation on screen and the user's reply is never pushed, red."""
    gate = asyncio.Event()
    ctx, c, rec, h = await _hub(monkeypatch, gate)
    try:
        tid = (await (await c.post("/v1/chat/threads", headers=h)).json())["thread_id"]
        job_id = (await (await c.post(f"/v1/chat/threads/{tid}/turns", json={"message": "level?"}, headers=h)).json())["job_id"]
        from printerpilot_hub import auth
        scratch = {"Authorization": "Bearer " + ctx.tokens.create(auth.SCRATCH_PREFIX + "proof")}
        r = await c.get(f"/v1/chat/jobs/{job_id}", headers=scratch)
        assert r.status in (200, 404), r.status
        assert ctx.chat.reply_alerts._looked == {}, "a scratch read must not count as the user looking"
        gate.set()
        await _until(lambda: ctx.chat.jobs[job_id].state == V.DONE)
        await _until(lambda: ctx.notices.sender.sent)
        assert len(ctx.notices.sender.sent) == 1
    finally:
        gate.set()
        await ctx.cameras.close()
        await c.close()
        rec.close()


async def test_reading_a_scratch_conversation_is_not_the_owner_looking(monkeypatch):
    """MUTATION: drop the ``scratch`` check on the thread in ``server._seen`` -> the read is recorded, red."""
    gate = asyncio.Event()
    ctx, c, rec, h = await _hub(monkeypatch, gate)
    try:
        tid = (await (await c.post("/v1/chat/threads", headers=h)).json())["thread_id"]
        t = ctx.chat.threads.get(tid)
        t.scratch = True
        ctx.chat.threads.save(t)
        await c.get(f"/v1/chat/threads/{tid}", headers=h)
        assert ctx.chat.reply_alerts._looked == {}
    finally:
        gate.set()
        await ctx.cameras.close()
        await c.close()
        rec.close()
