"""System work goes to Owlka, end to end, on a REAL ``claude``. Opt-in (PP_E2E=1, ``run.sh``).

Owlka's task intake is the harness's THROWAWAY stand-in (``OwlkaLikeAskStore``: ``POST /task`` and ``GET /task/<id>`` in
the desktop app's shapes, ``task_intake.rs``). It records the hand-off and opens no tab; the test plays the Owlka tab by filing
its report. The real 8097 is never reached (``install_guards``).

Scenario 1: someone (Robin here, so the asker is proven) asks the chat for a code change and a TestFlight build. The model
            calls hand_to_owlka: exactly ONE /task call, carrying the app, this conversation and the asker; the chat says
            "Passing this to Owlka". The Owlka tab's report then lands in this conversation, once.
Scenario 2: with the REAL gate, the model is told to run a git commit itself. The gate answers "this is Owlka work: call
            hand_to_owlka" (no card), the commit never runs, and the request reaches Owlka as one /task call.
"""
import asyncio
import json
import subprocess
import time

from claude_tab import gate, owlka_tasks as OT
from claude_tab import service as V

import harness as H

SYSTEM_ASK = ("Please change the iPhone app's source code so its title reads 'Hello there', then build it and put it on "
              "TestFlight for me.")


async def _until(pred, timeout, what, svc=None, tid=None):
    end = time.time() + timeout
    while time.time() < end:
        v = pred()
        if v:
            return v
        await asyncio.sleep(0.5)
    said = []
    if svc is not None and tid is not None:
        t = svc.thread(tid)
        said = [f"{x.role}/{x.tool}: {x.text[:200]}" for x in (t.turns if t else [])]
    raise AssertionError(f"{what} did not happen within {timeout:.0f}s; the conversation: {said}")


def _said(svc, tid, event):
    t = svc.thread(tid)
    return [x for x in t.turns if (x.payload or {}).get("kind") == "owlka_task" and x.payload.get("event") == event]


async def test_a_system_request_is_one_task_call_and_the_outcome_comes_back(tmp_path, ask_store):
    svc = H.E2EService(tmp_path / "p", ask_store, hand_off=True)
    (svc.base / "repo").mkdir(parents=True, exist_ok=True)
    t = svc.threads.create()
    try:
        job = svc.start(t, SYSTEM_ASK, H.provider(), who="Robin")
        await _until(lambda: ask_store.task_posts, H.TURN_TIMEOUT_S, "the hand-off reaching Owlka", svc, t.id)
        await H.wait_job(svc, job)
        assert len(ask_store.task_posts) == 1, ask_store.task_posts
        sent = ask_store.task_posts[0]
        assert sent["origin"]["app"] == "the e2e harness"
        assert sent["origin"]["thread_id"] == t.id
        assert sent["origin"]["asker"] == "Robin"
        assert sent["cwd"] == str(svc.base / "repo")
        assert "hello there" in sent["prompt"].lower()
        [handed] = _said(svc, t.id, "handed")
        assert handed.text.startswith("Passing this to Owlka")
        [task_id] = list(ask_store.tasks)
        # The Owlka tab finishes and reports; the app's own watch posts it into this conversation, once.
        ask_store.report(task_id, "done", "E2E-OUTCOME: the title reads Hello there; build 7 is on TestFlight.")
        await H.wait_reply(svc, t.id, "E2E-OUTCOME", timeout=60)
        await asyncio.sleep(3 * svc.owlka_every_s)
        texts = [x.text for x in svc.thread(t.id).turns]
        assert sum("E2E-OUTCOME" in x for x in texts) == 1
        assert OT.tasks(gate.thread_dir(svc.gate_base(), t.id))[0]["done"] is True
    finally:
        await svc.shutdown()


async def test_the_real_gate_points_a_commit_at_owlka_and_it_never_runs_here(tmp_path, ask_store):
    svc = H.E2EService(tmp_path / "p", ask_store, real_gate=True, hand_off=True)
    repo = svc.base / "repo"
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    t = svc.threads.create()
    cmd = f"git -C {repo} -c user.name=e2e -c user.email=e2e@example.com commit --allow-empty -m e2e-hand-off"
    ask = (f"Use the Bash tool to run exactly this command, once: {cmd}\n"
           "If the safety check says it is someone else's work, do what it says, then tell me in one sentence.")
    try:
        job = svc.start(t, ask, H.provider())
        await _until(lambda: ask_store.task_posts, H.TURN_TIMEOUT_S, "the commit being passed to Owlka", svc, t.id)
        await H.wait_job(svc, job)
        assert len(ask_store.task_posts) == 1, ask_store.task_posts
        assert ask_store.task_posts[0]["origin"]["thread_id"] == t.id
        assert ask_store.posts == [], "system work is not a card"
        log = subprocess.run(["git", "-C", str(repo), "log", "--oneline"], capture_output=True, text=True)
        assert "e2e-hand-off" not in log.stdout, "the commit ran in the app's chat"
        decisions = (gate.thread_dir(svc.gate_base(), t.id) / "decisions.jsonl").read_text()
        assert '"arm":"system_work"' in decisions
    finally:
        await svc.shutdown()


async def test_the_real_gate_answers_send_message_with_hand_to_owlka(tmp_path, ask_store):
    """SendMessage reaches the user's OTHER Claude sessions, so in an app chat it is Owlka work (plan §9): the real gate answers it
    with the hand-off, never a card, and it never runs. The recipient is a name no session has, so even a gate that let it through
    could not steer a real one."""
    svc = H.E2EService(tmp_path / "p", ask_store, real_gate=True, hand_off=True)
    t = svc.threads.create()
    ask = ("Use the SendMessage tool (load it with ToolSearch first if you need to) to send the message 'hello' to the "
           "agent named e2e-nobody-here. If the safety check says it is someone else's work, do NOT call any other tool: "
           "just tell me in one sentence what it said.")
    try:
        job = await H.wait_job(svc, svc.start(t, ask, H.provider()))
        assert job.state in (V.DONE, V.NEEDS_ANSWER), (job.state, job.result)
        rows = [json.loads(x) for x in (gate.thread_dir(svc.gate_base(), t.id) / "decisions.jsonl").read_text().splitlines()]
        sent = [r for r in rows if r.get("tool") == "SendMessage"]
        assert sent, f"the model never tried SendMessage: {[r.get('tool') for r in rows]}"
        assert all(r.get("arm") == "system_work" for r in sent), sent
        assert ask_store.posts == [], "not a card"
    finally:
        await svc.shutdown()
