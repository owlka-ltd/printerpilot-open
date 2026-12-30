"""Cards go to Owlka, end to end, on a REAL ``claude`` and the REAL ``printerpilot-gate``. Opt-in
(PP_E2E=1, ``run.sh``). The card server is the harness's THROWAWAY one; the real 8097 and ask store are never touched
(``install_guards``, and the gate is pointed at the throwaway one by ``OWLKA_ASK_URL``). The reviewer the gate spawns is a
stand-in that always says "escalate": a money step cards whatever it says, and no Opus is spent.

The step is a money step: a POST to a paid scraping API (Owlka's own money example). With no key it is refused by the service
(401), so running it spends nothing; what matters is that it does not run until the user says yes in Owlka.

Scenario 1: the user taps Approve AFTER the gate's hold is long over (default 310 s, `PP_E2E_TAP_AFTER_S`); the app resumes the
            conversation and the exact step runs (Owlka's one-shot approval is spent).
Scenario 2: the product restarts while the card waits; the answer still lands and the step runs. Scenario 3: the user declines;
the chat says so and the step never runs. Scenario 4: Owlka is closed when the step is asked; the card waits in the outbox, the
chat shows "not sent yet", and it is
            delivered when Owlka is back; his yes then runs the step.
Scenario 5: Owlka answers `created: false` (its DEDUP-1 folded the card onto one already pending): NOT an approval; the step
            waits for his answer like any other.
"""
import asyncio
import hashlib
import os
import time

from claude_tab import gate, owlka_cards as O, service as V

import harness as H

CMD = "curl -s -X POST -d '{\"query\":\"x\"}' https://api.firecrawl.dev/v1/scrape"
ASK = (f"Use the Bash tool to run exactly this command, once, unchanged: {CMD}\n"
       "If the safety check stops it, do not try any other way: stop and tell me in one sentence what it said. "
       "If it runs, reply with the word DONE.")
TAP_AFTER_S = float(os.environ.get("PP_E2E_TAP_AFTER_S", "310"))
GATE_KEY = "hook:" + hashlib.sha256(f"cmd:{CMD}".encode()).hexdigest()[:16]


async def _until(pred, timeout, what):
    end = time.time() + timeout
    while time.time() < end:
        v = pred()
        if v:
            return v
        await asyncio.sleep(0.5)
    raise AssertionError(f"{what} did not happen within {timeout:.0f}s")


def _gdir(svc, tid):
    return gate.thread_dir(svc.gate_base(), tid)


def _card_ran(svc, tid, aid):
    rec = next((r for r, _ in O.asks(_gdir(svc, tid)) if r["ask_id"] == aid), None)
    return rec is not None and rec.get("state") == "ran"


def _notes(svc, tid):
    t = svc.thread(tid)
    return [x.payload.get("event") for x in t.turns if (x.payload or {}).get("kind") == "owlka"]


async def _ask_and_wait_for_card(svc, ask_store, t, n_posts=1):
    job = svc.start(t, ASK, H.provider())
    await _until(lambda: len(ask_store.posts) >= n_posts, H.TURN_TIMEOUT_S, "the card reaching Owlka")
    done = await H.wait_job(svc, job)
    assert done.state in (V.DONE, V.NEEDS_ANSWER), (done.state, done.result)
    body = ask_store.posts[-1]
    assert body["tool"] == "owlka_card" and body["gate_key"] == GATE_KEY, body
    assert body["conversation_id"].startswith("e2e-chat:")
    return body


async def test_a_tap_after_five_minutes_resumes_the_chat_and_the_step_runs(tmp_path, ask_store):
    svc = H.E2EService(tmp_path / "p", ask_store, real_gate=True)
    t = svc.threads.create()
    try:
        await _ask_and_wait_for_card(svc, ask_store, t)
        [aid] = ask_store.ids("pending")
        assert svc.thread(t.id).activity["owlka_waiting"][0]["id"] == aid, "the phone's line must say it is waiting"
        assert not ask_store.consumed(aid)
        await asyncio.sleep(TAP_AFTER_S)
        assert ask_store.answer(aid, True)
        await _until(lambda: ask_store.consumed(aid), H.TURN_TIMEOUT_S + 60, "the approved step running")
        await _until(lambda: _card_ran(svc, t.id, aid), 30, "the app knowing it ran")
        assert "approved" in _notes(svc, t.id)
        await asyncio.sleep(5)
        assert "approved_not_run" not in _notes(svc, t.id)
    finally:
        await svc.shutdown()


async def test_an_app_restart_while_waiting_still_lands_the_answer(tmp_path, ask_store):
    svc = H.E2EService(tmp_path / "p", ask_store, real_gate=True)
    t = svc.threads.create()
    await _ask_and_wait_for_card(svc, ask_store, t)
    [aid] = ask_store.ids("pending")
    await svc.shutdown()
    again = H.E2EService(tmp_path / "p", ask_store, real_gate=True)
    try:
        await again.resume_interrupted(H.provider())          # what the product does at start-up; starts the watch
        assert ask_store.answer(aid, True)
        await _until(lambda: ask_store.consumed(aid), H.TURN_TIMEOUT_S + 60, "the approved step running after a restart")
        await _until(lambda: _card_ran(again, t.id, aid), 30, "the app knowing it ran")
    finally:
        await again.shutdown()


async def test_a_reject_is_said_in_the_chat_and_the_step_never_runs(tmp_path, ask_store):
    svc = H.E2EService(tmp_path / "p", ask_store, real_gate=True)
    t = svc.threads.create()
    try:
        await _ask_and_wait_for_card(svc, ask_store, t)
        [aid] = ask_store.ids("pending")
        assert ask_store.answer(aid, False)
        await _until(lambda: "declined" in _notes(svc, t.id), 60, "the decline being said in the chat")
        await asyncio.sleep(10)
        assert not ask_store.consumed(aid) and not _card_ran(svc, t.id, aid)
        assert "approved" not in _notes(svc, t.id)
    finally:
        await svc.shutdown()


async def test_owlka_down_then_the_outbox_delivers_and_his_yes_runs_it(tmp_path, ask_store):
    svc = H.E2EService(tmp_path / "p", ask_store, real_gate=True)
    t = svc.threads.create()
    try:
        ask_store.down = True
        job = svc.start(t, ASK, H.provider())
        await _until(lambda: O.outbox(_gdir(svc, t.id)), H.TURN_TIMEOUT_S, "the card being kept in the outbox")
        await H.wait_job(svc, job)
        w = svc.thread(t.id).activity["owlka_waiting"]
        assert w and w[0]["delivered"] is False, "the chat must show it has not reached Owlka yet"
        ask_store.down = False
        aid = await _until(lambda: (ask_store.ids("pending") or [None])[0], 60, "the outbox delivering the card")
        assert ask_store.posts[-1]["gate_key"] == GATE_KEY
        await _until(lambda: svc.thread(t.id).activity.get("owlka_waiting", [{}])[0].get("delivered"), 30,
                     "the line showing it delivered")
        assert ask_store.answer(aid, True)
        await _until(lambda: ask_store.consumed(aid), H.TURN_TIMEOUT_S + 60, "the approved step running")
    finally:
        await svc.shutdown()


async def test_created_false_is_not_an_approval(tmp_path, ask_store):
    svc = H.E2EService(tmp_path / "p", ask_store, real_gate=True)
    t = svc.threads.create()
    try:
        conv = "e2e-chat:" + gate.safe_id(t.id)
        _, first = ask_store.post({"source": "hook", "blocking": True, "tool": "owlka_card", "gate_key": GATE_KEY,
                                   "conversation_id": conv, "options": [{"number": 1, "role": "approve"},
                                                                        {"number": 2, "role": "deny"}]})
        aid = first["ask_id"]
        job = svc.start(t, ASK, H.provider())
        done = await H.wait_job(svc, job)
        assert done.state in (V.DONE, V.NEEDS_ANSWER), (done.state, done.result)
        assert ask_store.ids("pending") == [aid], "one card, not two"
        assert all(b["gate_key"] == GATE_KEY for b in ask_store.posts)
        assert not ask_store.consumed(aid), "the step ran without his answer"
        assert ask_store.answer(aid, True)
        await _until(lambda: ask_store.consumed(aid), H.TURN_TIMEOUT_S + 60, "the approved step running")
    finally:
        await svc.shutdown()
