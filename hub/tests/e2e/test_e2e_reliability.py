"""Chat engine end-to-end, plan step 2: the reliability fixes on a REAL ``claude``.
Opt-in (PP_E2E=1, see conftest.py). Scenario 5 (only ``claude`` killed mid-turn resumes) is test_e2e_chat.py's third test.

Scenario 1: the product dies WITHOUT shutting its tabs down (another app never did); the ``claude`` it left running is ended
by
            its recorded pid before the session is resumed, so there is one process on the session, not two.
Scenario 2: a follow-up sent while the tab worked, then the product restarts: the resumed tab is handed EVERY unanswered
            message and answers both.
"""
import asyncio

from claude_tab import osops, service as V

import harness as H
from test_e2e_chat import LONG_TASK, WORD

FRUIT = "MANGO"


def _on_session(sid: str) -> list[int]:
    """Every live process whose command line carries this session id: the tab's own ``claude`` only."""
    return sorted(pid for pid, (_g, cmd) in (osops.processes() or {}).items() if sid in cmd)


async def _abandon(svc: V.TabService) -> None:
    """The product process dying with no shutdown: its event-loop work stops, its ``claude`` children do not. A process
    that dies runs none of its handlers, so `_stopping` is set first: without it, cancelling `_run` here would write the
    thread `interrupted`, which a real death never does (the first run of this scenario failed on exactly that)."""
    svc._stopping = True
    for s in svc.sessions.values():
        s.quiet_exit = True
        for t in (s._reader, s._stderr):
            if t is not None:
                t.cancel()
    for j in list(svc.jobs.values()):
        if j.task is not None:
            j.task.cancel()
    if svc._watcher is not None:
        svc._watcher.cancel()
    await asyncio.sleep(0.5)


async def test_a_product_that_died_without_shutting_down_leaves_no_second_claude(product, ask_store):
    t = product.threads.create()
    job = product.start(t, LONG_TASK, H.provider())
    await H.wait_tool(product, "Bash")
    await asyncio.sleep(2)
    assert job.state == V.RUNNING, ("the turn ended before the product died: the scenario would prove nothing", job.result)
    sid = product.threads.get(t.id).session_id
    left = product.sessions[t.id].proc.pid
    await _abandon(product)
    assert left in _on_session(sid), "the dead product's claude is still running (the orphan)"

    again = H.E2EService(product.base, ask_store)
    try:
        assert await again.resume_interrupted(H.provider()) == 1
        assert left not in _on_session(sid), "the leftover was ended before the session was resumed"
        await asyncio.sleep(3)
        assert _on_session(sid) == [again.sessions[t.id].proc.pid], "exactly one claude on the session"
        done = await H.wait_job(again, next(iter(again.jobs.values())))
        assert done.state == V.DONE, (done.state, done.result)
        await H.wait_reply(again, t.id, WORD)
    finally:
        await again.shutdown()
        osops.kill_tree(left)
    assert _on_session(sid) == [], "a clean shutdown leaves nothing running"


async def test_a_restart_hands_back_every_unanswered_message(product, ask_store):
    t = product.threads.create()
    first = product.start(t, LONG_TASK, H.provider())
    await H.wait_tool(product, "Bash")
    follow = f"Also, in your final reply, include the word {FRUIT}."
    assert product.start(product.thread(t.id), follow, H.provider()) is first, "a follow-up joins the running job"
    await asyncio.sleep(1)
    assert first.state == V.RUNNING, ("the turn ended before the restart: the scenario would prove nothing", first.result)
    await product.shutdown()
    for j in list(product.jobs.values()):
        if j.task is not None:
            j.task.cancel()
    await asyncio.sleep(0.5)

    again = H.E2EService(product.base, ask_store)
    try:
        assert await again.resume_interrupted(H.provider()) == 1
        done = await H.wait_job(again, next(iter(again.jobs.values())))
        assert done.state == V.DONE, (done.state, done.result)
        reply = await H.wait_reply(again, t.id, FRUIT)
        assert H.customer_messages(again, t.id) == [LONG_TASK, follow], "both kept once, neither lost nor doubled"
        assert WORD in reply.upper() or await H.wait_reply(again, t.id, WORD)
    finally:
        await again.shutdown()
