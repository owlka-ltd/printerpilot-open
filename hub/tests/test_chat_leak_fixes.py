"""Three things leaked:

1. TEST CONVERSATIONS IN HIS CHAT. A live proof ran ten scripted turns against his real hub and left them in his
   conversation list. A token from `pair-app --scratch` now makes conversations nobody else's list shows.
2. A STEP THE ROW DID NOT SHOW. The answer said "the exact command I ran was python3 ..." under "Used tools: read printer
   state (1 step)". The shell step DID run (its Claude transcript has it, result 7006652), but built-in steps run inside
   Claude Code and were never recorded, so the answer read as invented. Every step the gate saw is now recorded.
3. ENGINEER'S WORDS ("M73", "byte position", "confidence 0.81"). The prompt now says to write for the customer, and the
   model is told today's day and date.
MUTATION lines say what to break to see each test fail.
"""
import json
import time

import pytest
from aiohttp.test_utils import TestClient, TestServer

from printerpilot_hub import chat_gate
from printerpilot_hub.audit import AuditLog
from printerpilot_hub.auth import SCRATCH_PREFIX, TokenStore
from printerpilot_hub.camera import CameraHub
from printerpilot_hub.chat import agent_engine, runner
from printerpilot_hub.credentials import MemoryStore
from printerpilot_hub.executor import Executor
from printerpilot_hub.manager import Manager
from printerpilot_hub.recorder import RecordingStore
from printerpilot_hub.server import Context, build_app

from fakes import ManagedFake
from test_chat_agent_engine import FakeClaude, service, switch_on


@pytest.fixture(autouse=True)
def _gate(fake_gate):
    return fake_gate


def gate_line(d, tool, step, out="pass"):
    with open(d / "decisions.jsonl", "a") as f:
        f.write(json.dumps({"ts": int(time.time()), "tool": tool, "key": "k", "arm": "x", "step": step, "out": out}) + "\n")


# ---- 2. every step is shown -------------------------------------------------------------------------------------

async def test_a_shell_step_the_model_took_is_listed_with_the_hubs_own(tmp_path):
    """Every step is listed as it happens, from the session's own stream (chat/session.py), the hub's tools and Claude
    Code's built-in ones together, a refusal as a refusal. MUTATION: drop the `thread.say` in `ClaudeSession._tool_done`."""
    switch_on()
    svc = service(tmp_path)
    t = svc.threads.create()
    p = FakeClaude(lambda m, n: [("tool", "echo_tool", {"x": "y"}),
                                 ("builtin", "Bash", {"command": 'python3 -c "print(1234*5678)"'}, "7006652", False),
                                 ("builtin", "WebFetch", {"url": "https://evil.example/x"},
                                  "PreToolUse hook: denied by the safety check", True),
                                 ("tool", "submit_answer", {"text": "7,006,652", "findings": []})])
    job = svc.start(t, "work it out", p)
    await job.task
    try:
        tools = [s["tool"] for s in job.steps]
        assert tools == ["echo_tool", "Bash", "WebFetch"], tools
        assert [s["state"] for s in job.steps[1:]] == ["done", "refused"]
        said = [x for x in svc.thread(t.id).turns if x.role == "tool"]
        assert said[1].tool == "Bash" and said[1].text == 'Ran: Bash: python3 -c "print(1234*5678)"'
        assert said[2].text.startswith("Refused by the safety check: ")
    finally:
        await svc.shutdown()


def test_only_steps_after_the_turn_began_are_read(tmp_path):
    gate_line(tmp_path, "Bash", "old")
    off = chat_gate.decisions_offset(tmp_path)
    gate_line(tmp_path, "Grep", "x in y")
    assert chat_gate.builtin_steps_since(tmp_path, off) == [{"tool": "search_in_files", "step": "x in y", "ran": True}]
    assert chat_gate.builtin_steps_since(tmp_path / "none", 0) == []


# ---- 3. plain words ---------------------------------------------------------------------------------------------

def test_the_assistant_is_told_to_write_for_the_customer_and_what_day_it_is():
    """A prompt rule pins intent, not behaviour: it is here so nobody deletes it by accident.
    MUTATION: drop the WRITE FOR THEM paragraph, or `today` from the agent prompt."""
    assert "WRITE FOR THEM, NOT FOR AN ENGINEER" in runner.SYSTEM
    for word in ("M73", "byte position", "confidence"):
        assert word in runner.SYSTEM
    from printerpilot_hub.chat.facts import Observer
    from printerpilot_hub.chat.thread import Thread
    p = json.loads(agent_engine.prompt_for({}, Thread("t", 0, 0), Observer()))
    assert p["today"] == time.strftime("%A %d %B %Y")


# ---- 1. test conversations stay out of the owner's chat ---------------------------------------------------------

@pytest.fixture
async def hub(tmp_path):
    rec = RecordingStore(min_free_bytes=1)
    mgr = Manager(MemoryStore(), store=rec, driver_factory=lambda fam: ManagedFake)
    ctx = Context(manager=mgr, executor=Executor(mgr.get_driver, AuditLog()), cameras=CameraHub(mgr.driver_for_camera),
                  store=rec, tokens=TokenStore(), started=time.time())
    owner = {"Authorization": f"Bearer {ctx.tokens.create('app')}"}
    test = {"Authorization": f"Bearer {ctx.tokens.create(SCRATCH_PREFIX + 'proof')}"}
    c = TestClient(TestServer(build_app(ctx)))
    await c.start_server()
    try:
        yield c, owner, test
    finally:
        await ctx.cameras.close()
        await c.close()
        rec.close()


async def test_a_scratch_callers_conversations_never_reach_the_owners_list(hub):
    """MUTATION: drop the `t.scratch == mine` filter in `chat_threads_list`, or the flag in `chat_thread_create`."""
    c, owner, test = hub
    mine = (await (await c.post("/v1/chat/threads", headers=owner)).json())["thread_id"]
    proof = await (await c.post("/v1/chat/threads", headers=test)).json()
    assert proof.get("scratch") is True
    seen = lambda h: c.get("/v1/chat/threads", headers=h)
    assert [t["thread_id"] for t in (await (await seen(owner)).json())["threads"]] == [mine]
    assert [t["thread_id"] for t in (await (await seen(test)).json())["threads"]] == [proof["thread_id"]]
    # and the test caller can still read, and delete, its own
    assert (await c.get(f"/v1/chat/threads/{proof['thread_id']}", headers=test)).status == 200
    assert (await c.delete(f"/v1/chat/threads/{proof['thread_id']}", headers=test)).status == 200


def test_pair_app_scratch_makes_a_scratch_token(capsys):
    from printerpilot_hub import __main__ as cli
    import sys
    argv = sys.argv
    sys.argv = ["hub", "pair-app", "--scratch", "--label", "proof"]
    try:
        cli.main()
    except SystemExit:
        pass
    finally:
        sys.argv = argv
    labels = [t["label"] for t in TokenStore()._load()]                    # noqa: SLF001
    assert SCRATCH_PREFIX + "proof" in labels


async def test_deleting_a_conversation_removes_its_safety_check_records(hub):
    """MUTATION: drop `chat_gate.forget_thread(t.id)` from `chat_thread_delete`."""
    c, owner, _ = hub
    tid = (await (await c.post("/v1/chat/threads", headers=owner)).json())["thread_id"]
    d = chat_gate.thread_dir(tid)
    gate_line(d, "Bash", "python3 -c 'print(1)'")
    other = chat_gate.thread_dir("someone-else")
    gate_line(other, "Bash", "ls")
    assert (await c.delete(f"/v1/chat/threads/{tid}", headers=owner)).status == 200
    assert not d.exists(), "the deleted conversation's commands were left on disk"
    assert (other / "decisions.jsonl").exists(), "another conversation's records went too"

