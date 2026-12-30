"""The shared tab engine's reliability fixes, on the toy
product from test_claude_tab_engine.py, so they hold for EVERY product (the apps that share it).

  1 no orphans: a `claude` left running by a product that stopped is ended by its recorded pid (never by name) before the
    same session is resumed;
  2 a resume hands back every unanswered message, not only the last;
  3 the same client_id twice is one message, durably (across a restart);
  4 a message during start-up is queued, never ChatBusy;
  6 a reply is never cut short.
(5, `claude` killed mid-turn resumes, is in test_chat_agent_engine.py and the e2e harness.)

MUTATION lines say what to break to see each test fail."""
import asyncio
import json
import subprocess
import sys
import time
import uuid

import pytest

from claude_tab import osops, service as V, session as S
from claude_tab.thread import CUT_NOTE, MAX_TURN_TEXT

from test_claude_tab_engine import Provider, ToySvc, _job_done


def _answer_with(text):
    async def script(prov, proc, msg):
        proc.emit({"type": "assistant", "message": {"content": [{"type": "text", "text": text(msg)}]}})
        proc.emit({"type": "result", "is_error": False, "result": ""})
    return script


# ---- 6: full replies -------------------------------------------------------------------------------------------------
async def test_a_long_reply_is_kept_whole(tmp_path):
    """A 12,000-character answer reaches the person whole. MUTATION: put back `[:6000]` (MAX_TEXT 6000) in service.py, or
    `text[:MAX_MESSAGE]` in `Thread.say`."""
    long = ("The quick brown fox jumps over the lazy dog. " * 300)[:12_000]
    prov, svc = Provider(_answer_with(lambda m: long)), ToySvc(tmp_path)
    t = svc.threads.create()
    try:
        job = await _job_done(svc, svc.start(t, "write a lot", prov))
        assert job.result["text"] == long
        reply = [x for x in svc.threads.get(t.id).turns if x.role == "assistant"][-1]
        assert reply.text == long, f"cut to {len(reply.text)} on disk"
    finally:
        await svc.shutdown()


def test_a_runaway_reply_is_cut_and_says_so():
    """Only a runaway is cut, and never silently. MUTATION: return `text[:cap]` from `clip_turn`."""
    out = V.clip_reply("x" * (MAX_TURN_TEXT + 500))
    assert len(out) == MAX_TURN_TEXT and out.endswith(CUT_NOTE.format(n=MAX_TURN_TEXT))
    assert V.clip_reply("  short  ") == "short"


# ---- 3: one message once -----------------------------------------------------------------------------------------------
async def test_the_same_client_id_twice_is_one_message_even_after_a_restart(tmp_path):
    """A phone that retries a send gets the first send's job; nothing is saved or answered twice, and that holds after
    the product restarts (the id is on the saved message). MUTATION: drop the `duplicate` call at the top of `start`, or
    stop saving `client_id` in `customer_payload`."""
    gate = asyncio.Event()

    async def script(prov, proc, msg):
        await gate.wait()
        proc.emit({"type": "assistant", "message": {"content": [{"type": "text", "text": "ok"}]}})
        proc.emit({"type": "result", "is_error": False, "result": ""})

    prov, svc = Provider(script), ToySvc(tmp_path)
    t = svc.threads.create()
    try:
        first = svc.start(t, "book swimming", prov, client_id="c-1")
        again = svc.start(svc.thread(t.id), "book swimming", prov, client_id="c-1")      # before it is on disk
        assert again is first
        await asyncio.sleep(0.2)
        assert svc.start(svc.thread(t.id), "book swimming", prov, client_id="c-1") is first   # while it runs
        gate.set()
        await _job_done(svc, first)
        assert svc.start(svc.thread(t.id), "book swimming", prov, client_id="c-1") is first   # after it ended
        assert [x.text for x in svc.threads.get(t.id).turns if x.role == "customer"] == ["book swimming"]
        assert len(prov.messages) == 1
    finally:
        await svc.shutdown()

    after = ToySvc(tmp_path)                                                    # the product restarted
    try:
        job = after.start(after.thread(t.id), "book swimming", prov, client_id="c-1")
        assert job.state == V.DONE and job.thread_id == t.id
        assert after.job(job.id) is job, "the phone can poll it"
        assert [x.text for x in after.threads.get(t.id).turns if x.role == "customer"] == ["book swimming"]
        other = await _job_done(after, after.start(after.thread(t.id), "and tennis", prov, client_id="c-2"))
        assert other is not job and other.state == V.DONE, "a new id is a new message"
    finally:
        await after.shutdown()


async def test_a_retry_of_a_first_message_lost_to_a_restart_mid_start_is_answered(tmp_path):
    """Never lose a message. The first message of a brand-new conversation was saved, then the product restarted before
    its session started: `resume_interrupted` skips it (no session yet), so the phone's retry is the only thing left that
    can get it answered. It must start a turn, not return the finished "Already received" stand-in.
    MUTATION: return `self._stand_in(thread, cid)` for an unanswered message in `duplicate`."""
    svc0 = ToySvc(tmp_path)
    t = svc0.threads.create()
    t.say("customer", "book swimming", payload={"client_id": "c-9", "job_id": "gone-with-the-restart", "who": "Robin"})
    t.status = "running"                               # session_id minted, never started
    t.session_id = str(uuid.uuid4())
    svc0.threads.save(t)

    prov, svc = Provider(_answer_with(lambda m: "Booked.")), ToySvc(tmp_path)
    try:
        assert await svc.resume_interrupted(prov) == 0, "the scenario: resume does not pick it up"
        assert svc.duplicate(svc.thread(t.id), "c-9") is None, "a route without a provider hands it on to `start`"
        job = svc.start(svc.thread(t.id), "book swimming", prov, client_id="c-9")
        assert job.state in (V.QUEUED, V.RUNNING), "a turn, not the finished stand-in"
        done = await _job_done(svc, job)
        assert done.state == V.DONE and done.result["text"] == "Booked." and done.who == "Robin"
        assert len(prov.messages) == 1 and "book swimming" in prov.messages[0][1]
        assert [x.text for x in svc.threads.get(t.id).turns if x.role == "customer"] == ["book swimming"], "saved once"
        again = svc.start(svc.thread(t.id), "book swimming", prov, client_id="c-9")
        assert again is done and len(prov.messages) == 1, "answered now: a further retry is not answered again"
    finally:
        await svc.shutdown()


# ---- 4: a message during start-up ----------------------------------------------------------------------------------------
class SlowContext(ToySvc):
    """Reading the context takes a while, as another app's ledger read and PrinterPilot's primer do: the window in
    which the turn has claimed the conversation but its session is not yet taking messages."""

    def __init__(self, base, gate):
        super().__init__(base)
        self.gate = gate

    async def context_for(self, session, message):
        await self.gate.wait()
        return {}


async def test_a_message_during_start_up_is_queued_not_refused(tmp_path):
    """It used to be ChatBusy, a 409 the phone showed as "Didn't send". MUTATION: raise ChatBusy instead of `_queue` in
    `start`, or drop the `_drain` feed."""
    gate = asyncio.Event()
    prov, svc = Provider(_answer_with(lambda m: "answered: " + m.split("\n")[0])), SlowContext(tmp_path, gate)
    t = svc.threads.create()
    try:
        first = svc.start(t, "one", prov)
        await asyncio.sleep(0.05)
        s = svc.sessions.get(t.id)
        assert svc.is_running(t.id) and (s is None or not s.busy), "still starting"
        second = svc.start(svc.thread(t.id), "two", prov)                   # was: ChatBusy
        third = svc.start(svc.thread(t.id), "three", prov)
        assert second is first and third is first, "they join the turn that is starting"
        saved = [x.text for x in svc.threads.get(t.id).turns if x.role == "customer"]
        assert saved == ["one", "two", "three"], "saved at once, before the session takes them: never lost"
        gate.set()
        await _job_done(svc, first)
        for _ in range(100):
            if len(prov.messages) == 3 and not svc.is_running(t.id):
                break
            await asyncio.sleep(0.05)
        assert [m.split("\n")[0] for _, m in prov.messages] == ["one", "two", "three"], "in the order they were sent"
        said = [x.text for x in svc.threads.get(t.id).turns if x.role == "assistant"]
        assert any("two" in x for x in said) and any("three" in x for x in said)
    finally:
        await svc.shutdown()


async def test_a_message_after_the_session_started_never_overtakes_one_still_queued(tmp_path):
    """The session became busy, but a message queued during start-up has not been handed over yet: the next message
    goes behind it. MUTATION: drop the `if self._queued.get(thread.id)` branch at the top of `start`."""
    gate = asyncio.Event()
    prov, svc = Provider(_answer_with(lambda m: "answered: " + m.split("\n")[0])), SlowContext(tmp_path, gate)
    t = svc.threads.create()
    try:
        first = svc.start(t, "one", prov)
        await asyncio.sleep(0.05)
        svc.start(svc.thread(t.id), "two", prov)
        gate.set()
        for _ in range(400):
            s = svc.sessions.get(t.id)
            if s is not None and s.busy:
                break
            await asyncio.sleep(0)
        assert svc._queued.get(t.id), "the scenario: 'two' is still waiting when 'three' arrives"
        svc.start(svc.thread(t.id), "three", prov)
        await _job_done(svc, first)
        for _ in range(100):
            if len(prov.messages) == 3 and not svc.is_running(t.id):
                break
            await asyncio.sleep(0.05)
        assert [m.split("\n")[0] for _, m in prov.messages] == ["one", "two", "three"]
    finally:
        await svc.shutdown()


async def test_a_step_loop_provider_is_still_refused_while_a_turn_runs(tmp_path):
    """Only a product turn with no session (PrinterPilot's step loop for other AI providers) still refuses. MUTATION:
    drop `not self.engine_wanted(provider)` from `start`."""
    gate = asyncio.Event()
    svc = SlowContext(tmp_path, gate)
    svc.engine_wanted = lambda provider: False
    t = svc.threads.create()
    try:
        svc.start(t, "one", Provider(_answer_with(lambda m: "x")))
        await asyncio.sleep(0.05)
        with pytest.raises(V.ChatBusy):
            svc.start(svc.thread(t.id), "two", Provider(_answer_with(lambda m: "x")))
    finally:
        gate.set()
        await svc.shutdown()


async def test_a_queued_message_whose_starting_turn_failed_gets_a_turn_of_its_own(tmp_path):
    """The turn that was starting could not start at all: the queued message is still answered, not left saved and
    silent. MUTATION: drop the `tid not in self._live` branch of `_drain`."""
    gate = asyncio.Event()
    prov, svc = Provider(_answer_with(lambda m: "answered: " + m.split("\n")[0])), SlowContext(tmp_path, gate)
    t = svc.threads.create()
    fails = {"n": 1}
    real = svc.run_session_turn

    async def first_fails(*a, **k):
        if fails["n"]:
            fails["n"] -= 1
            raise RuntimeError("could not start")
        return await real(*a, **k)
    svc.run_session_turn = first_fails
    try:
        first = svc.start(t, "one", prov)
        await asyncio.sleep(0.05)
        svc.start(svc.thread(t.id), "two", prov)
        gate.set()
        await _job_done(svc, first)
        assert first.state == V.FAILED
        for _ in range(100):
            said = [x.text for x in svc.threads.get(t.id).turns if x.role == "assistant"]
            if any("answered: two" in x for x in said):
                break
            await asyncio.sleep(0.05)
        assert any("answered: two" in x for x in said), said
        assert [x.text for x in svc.threads.get(t.id).turns if x.role == "customer"] == ["one", "two"]
    finally:
        await svc.shutdown()


# ---- 2: resume hands back every unanswered message ---------------------------------------------------------------------
async def test_a_resume_hands_back_every_unanswered_message(tmp_path):
    """Three messages after the last final answer (one answered only in part, one with a photo): all three go back. The
    answered one before them does not. MUTATION: hand back only the last customer message in `resume_interrupted`, or
    stop at a `partial` answer in `unanswered`."""
    svc0 = ToySvc(tmp_path)
    t = svc0.threads.create()
    t.say("customer", "first, answered")
    t.say("assistant", "done", payload={"kind": "answer", "text": "done", "measured": []})
    t.say("customer", "second")
    t.say("customer", "third", payload={"attached_file": {"attachment_id": "a1", "name": "pic.jpg"}})
    t.say("assistant", "about the second", payload={"kind": "answer", "text": "x", "job_id": "j", "partial": True})
    t.say("assistant", "working", payload={"kind": "progress"})
    t.say("customer", "fourth")
    t.status, t.session_id, t.session_started = "running", str(uuid.uuid4()), True
    svc0.threads.save(t)

    prov, svc = Provider(_answer_with(lambda m: "carried on")), ToySvc(tmp_path)
    try:
        assert await svc.resume_interrupted(prov) == 1
        await _job_done(svc, next(iter(svc.jobs.values())))
        note = prov.messages[0][1]
        assert note.startswith(svc.restarted_note())
        rows = json.loads(note.split("<unanswered_messages>\n", 1)[1].split("\n</unanswered_messages>")[0])
        assert [r["text"] for r in rows] == ["second", "third", "fourth"]
        assert rows[1]["attached_files"] == [{"attachment_id": "a1", "name": "pic.jpg"}]
        assert "first, answered" not in note
        assert [x.text for x in svc.threads.get(t.id).turns if x.role == "customer"] == [
            "first, answered", "second", "third", "fourth"], "the note is not saved as a message"
    finally:
        await svc.shutdown()


# ---- 1: no orphans -------------------------------------------------------------------------------------------------------
_LEFTOVER = "import sys, time; time.sleep(120)"


def _spawn(*args):
    return subprocess.Popen([sys.executable, "-c", _LEFTOVER, *args], start_new_session=True)


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX processes")
def test_a_leftover_claude_is_ended_by_its_record_and_nothing_else_is(tmp_path):
    """A `claude` this product left running (it was restarted without shutting its tabs down: Another app never did) is
    ended before its session is resumed, so there are never two processes on one session. Identified by its recorded pid
    AND the session id on its command line, never by name: a recorded pid now running something else is left alone.
    MUTATION: drop the `sid in row[1]` check in `reap_leftovers` (the stranger dies), or never call `record_process`."""
    svc = ToySvc(tmp_path)
    sid = str(uuid.uuid4())
    ours = _spawn("--resume", sid)
    stranger = _spawn("--resume", str(uuid.uuid4()))       # the recorded pid reused by an unrelated process
    try:
        svc.record_process("t-ours", ours.pid, sid)
        svc.record_process("t-reused", stranger.pid, sid)
        assert svc.reap_leftovers() == 1
        assert ours.wait(5) is not None, "the leftover is gone"
        assert stranger.poll() is None, "a process that merely has a recorded pid is never touched"
        assert not list(svc.process_dir().glob("*.json")), "both records are settled"
    finally:
        for p in (ours, stranger):
            osops.kill_tree(p.pid)
            p.wait(5)


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX processes")
def test_a_recorded_pid_that_does_not_lead_its_group_is_left_alone(tmp_path):
    """A process that merely sits in some recorded group, not leading it, is never killed with that group.
    MUTATION: drop `pgid == pid` from the check in `reap_leftovers`."""
    svc = ToySvc(tmp_path)
    sid = str(uuid.uuid4())
    leader = subprocess.Popen([sys.executable, "-c", _LEFTOVER, "--leader"], process_group=0)
    member = subprocess.Popen([sys.executable, "-c", _LEFTOVER, "--resume", sid], process_group=leader.pid)
    try:
        d = svc.process_dir()
        d.mkdir(parents=True)
        (d / "t.json").write_text(json.dumps({"pid": member.pid, "pgid": leader.pid, "session_id": sid}))
        assert svc.reap_leftovers() == 0
        time.sleep(0.2)
        assert member.poll() is None and leader.poll() is None
    finally:
        for p in (member, leader):
            osops.kill_tree(p.pid)
            p.kill()
            p.wait(5)


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX processes")
async def test_a_tab_ends_its_own_leftover_before_it_resumes_and_records_and_forgets_its_process(tmp_path):
    """Per tab, at spawn, so a message in the seconds before the start-up sweep cannot start a second process on the
    session either; and a session's own process is written down while it runs and forgotten when it exits.
    MUTATION: drop the `reap` call in `_spawn`, or the `_forget` call in `_read`."""
    prov, svc = Provider(_answer_with(lambda m: "hi")), ToySvc(tmp_path)
    t = svc.threads.create()
    t.session_id, t.session_started = str(uuid.uuid4()), True
    svc.threads.save(t)
    leftover = _spawn("--resume", t.session_id)
    try:
        svc.record_process(t.id, leftover.pid, t.session_id)
        job = await _job_done(svc, svc.start(svc.thread(t.id), "hello", prov))
        assert job.state == V.DONE
        assert leftover.wait(5) is not None, "ended before the tab resumed the same session"
        rec = json.loads((svc.process_dir() / f"{t.id}.json").read_text())
        assert rec["pid"] == prov.procs[0].pid and rec["session_id"] == t.session_id
        await svc.close_session(t.id)
        assert not (svc.process_dir() / f"{t.id}.json").exists(), "an exited process is forgotten"
    finally:
        osops.kill_tree(leftover.pid)
        leftover.wait(5)
        await svc.shutdown()


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX processes")
def test_a_live_session_of_this_process_is_never_reaped(tmp_path):
    """MUTATION: drop the `pid in mine` skip in `reap_leftovers`."""
    svc = ToySvc(tmp_path)
    sid = str(uuid.uuid4())
    live = _spawn("--resume", sid)
    try:
        s = S.ClaudeSession.__new__(S.ClaudeSession)
        s.proc = type("P", (), {"pid": live.pid, "returncode": None})()
        svc.sessions["t1"] = s
        svc.record_process("t1", live.pid, sid)
        assert svc.reap_leftovers() == 0
        time.sleep(0.2)
        assert live.poll() is None
    finally:
        svc.sessions.pop("t1", None)
        osops.kill_tree(live.pid)
        live.wait(5)


async def test_a_claude_that_dies_while_the_product_stops_is_not_revived(tmp_path):
    """Stopping is not a crash: the tab is resumed when the product starts again, never respawned on the way down.
    MUTATION: drop the `_stopping` condition in `ClaudeSession._revive`."""
    svc = ToySvc(tmp_path)
    s = S.ClaudeSession.__new__(S.ClaudeSession)
    s.service, s.revives, s.saw_init = svc, 0, True
    s.thread = type("T", (), {"session_started": True, "id": "t1"})()
    spawned = []

    async def spawn(resume):
        spawned.append(resume)
        raise S.TabError("not in this test")
    s._spawn = spawn
    s.START_ERRORS, s.unconsumed, s.in_flight, s.job = (S.TabError,), [], {}, None
    svc._stopping = True
    assert await s._revive() is False and spawned == []
    svc._stopping = False
    assert await s._revive() is False and spawned == [True], "and while running it does try"
