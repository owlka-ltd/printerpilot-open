"""Chat engine end-to-end, on a REAL ``claude`` (opt-in: PP_E2E=1, see conftest.py and harness.py).

Scenario 1: a message gets a reply.
Scenario 2: the session process is killed mid-turn; the turn resumes and no message is lost. Two ways it dies:
  2a the product restarts (hub deploy / crash-and-relaunch): the engine's ``resume_interrupted`` path;
  2b only the ``claude`` process dies while the product keeps running (step 2: the same job resumes by itself).

Add a later step's scenarios as new test_e2e_*.py files using the ``product`` and ``ask_store`` fixtures.
"""
import asyncio

from claude_tab import service as V

import harness as H

WORD = "PINEAPPLE"
# NOT `sleep 30`: Claude Code refuses a leading `sleep` ("Blocked: sleep ...") and the model then backgrounds it and
# answers at once, so the turn is over before the kill and a scenario proves nothing (seen on the first step-2 run).
LONG_TASK = ("Use the Bash tool, in the foreground (not in the background), to run exactly this command: "
             "python3 -c \"import time; time.sleep(30); print('slept')\" . When it has finished, reply with "
             f"the single word {WORD} and nothing else.")


async def test_a_message_gets_a_reply(product, ask_store):
    t = product.threads.create()
    try:
        job = await H.wait_job(product, product.start(t, f"Reply with the single word {WORD} and nothing else.",
                                                      H.provider()))
        assert job.state == V.DONE, (job.state, job.result)
        assert WORD in job.result["text"].upper(), job.result["text"]
        assert H.customer_messages(product, t.id) == [f"Reply with the single word {WORD} and nothing else."]
        assert ask_store.rows("pending") == [], "a plain reply raises no card"
    finally:
        await product.shutdown()


async def test_a_product_restart_mid_turn_resumes_the_turn_and_loses_no_message(product, ask_store, tmp_path):
    t = product.threads.create()
    job = product.start(t, LONG_TASK, H.provider())
    await H.wait_tool(product, "Bash")
    await asyncio.sleep(2)                              # inside the sleep: genuinely mid-turn
    assert job.state == V.RUNNING, ("the turn ended before the restart: the scenario would prove nothing", job.result)
    await product.shutdown()                            # what the hub does on SIGTERM: kills every tab's process group
    for j in list(product.jobs.values()):
        if j.task is not None:
            j.task.cancel()
    await asyncio.sleep(0.5)
    assert product.threads.get(t.id).status == "running", "a tab mid-task must stay `running` on disk to be resumed"

    again = H.E2EService(product.base, ask_store)       # the product starting again on the same folders
    try:
        assert await again.resume_interrupted(H.provider()) == 1
        resumed = next(iter(again.jobs.values()))
        done = await H.wait_job(again, resumed)
        assert done.state == V.DONE, (done.state, done.result)
        await H.wait_reply(again, t.id, WORD)          # it may background the command and answer when it finishes
        assert H.customer_messages(again, t.id) == [LONG_TASK], "the message is kept once, never lost or doubled"
    finally:
        await again.shutdown()


async def test_the_session_process_killed_mid_turn_resumes_by_itself(product, ask_store):
    t = product.threads.create()
    try:
        job = product.start(t, LONG_TASK, H.provider())
        await H.wait_tool(product, "Bash")
        await asyncio.sleep(2)
        assert job.state == V.RUNNING, ("the turn ended before the kill: the scenario would prove nothing", job.result)
        session = product.sessions[t.id]
        H.kill_session_process(product, t.id)
        done = await H.wait_job(product, job)
        assert H.customer_messages(product, t.id) == [LONG_TASK], "the message is kept once"
        assert done.state == V.DONE, (done.state, done.result)
        assert done is job, "the SAME job carried on; it did not fail and wait for the person"
        assert session.revives == 1, "it was resumed after the kill"
        await H.wait_reply(product, t.id, WORD, timeout=120)
    finally:
        await product.shutdown()
