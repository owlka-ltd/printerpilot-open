"""A chat tab is a long-lived Claude Code session, as a reference app tab is (chat/session.py, plan
printerpilot-chat-owlka-parity).

The stand-in Claude below is a PROCESS that speaks stream-json on stdin/stdout like `claude -p --input-format stream-json`
does (measured against 2.1.314: a message written mid-turn is echoed by --replay-user-messages when it is taken in, and
one `result` can answer two messages), and it drives the hub's MCP server over real HTTP. So what is pinned is the wire
and the lifecycle, not a mock of the session. MUTATION lines say what to break to see each test fail."""
import asyncio
import json

import aiohttp
import pytest

from printerpilot_hub import mcp_turn, paths
from printerpilot_hub.chat import ChatService, ThreadStore, agent_engine, session as session_mod
from printerpilot_hub.chat.tools import ChatTool, ChatToolContext, ChatToolResult, ChatToolRegistry
from printerpilot_hub.llm.providers.claude_cli import ClaudeCLIProvider


class Printers:
    entries = {"u1": {"id": "u1", "host": "192.168.50.50"}}

    async def printers(self):
        return []


@pytest.fixture(autouse=True)
def _gate(fake_gate):
    """The engine refuses to run without Owlka's gate (test_chat_gate.py pins that); these tests are about the session."""
    return fake_gate


def switch_on():
    paths.config_dir().mkdir(parents=True, exist_ok=True)
    (paths.config_dir() / agent_engine.ENGINE_FILE).write_text(json.dumps({"engine": "agent"}))


# ---- the stand-in `claude` process --------------------------------------------------------------------------------
class FakeStdin:
    def __init__(self, proc):
        self.proc, self.buf, self.closed = proc, b"", False

    def write(self, data):
        self.buf += data
        while b"\n" in self.buf:
            line, self.buf = self.buf.split(b"\n", 1)
            self.proc.lines.append(json.loads(line))
            asyncio.ensure_future(self.proc.claude.on_line(self.proc, json.loads(line)))

    async def drain(self):
        if self.proc.returncode is not None:
            raise ConnectionResetError("closed")

    def close(self):
        self.closed = True
        self.proc.exit(0)


class FakeProc:
    def __init__(self, claude, argv):
        self.claude, self.argv, self.lines = claude, argv, []
        self.stdout, self.stderr = asyncio.StreamReader(), asyncio.StreamReader()
        self.stdin = FakeStdin(self)
        self.returncode, self.pid = None, 2 ** 22 + 12345
        self._exit = asyncio.Event()

    def emit(self, ev):
        if self.returncode is None:
            self.stdout.feed_data((json.dumps(ev) + "\n").encode())

    def exit(self, code=0, err=""):
        if self.returncode is None:
            if err:
                self.stderr.feed_data(err.encode() + b"\n")
            self.returncode = code
            self.stdout.feed_eof()
            self.stderr.feed_eof()
            self._exit.set()

    def kill(self):
        self.exit(-9)

    async def wait(self):
        await self._exit.wait()
        return self.returncode


class FakeClaude(ClaudeCLIProvider):
    """`script(msg_text, n)` -> list of steps for the n-th message: ("tool", name, args) calls the hub's MCP tool,
    ("builtin", name, input, result, is_error), ("text", words), ("sleep", s), ("hold", event). Ends with a `result`."""

    def __init__(self, script=None, model="opus"):
        if isinstance(script, list):              # the older shape: MCP calls on the first message, then prose
            calls = list(script)
            script = lambda m, n: ([("tool", c[0], c[1]) for c in calls] + [("text", "prose after the tools")]
                                   if n == 1 else [])
        self.model, self.script, self.procs, self.messages = model, script or (lambda m, n: []), [], []
        self.exhaust_on: set = set()
        self.seen: dict = {}

    async def before(self, proc, text):
        """A test's hook: runs as a message arrives, before its steps."""

    def _binary(self):
        return "/usr/bin/true"

    async def open_session(self, *, model, extra, cwd):
        p = FakeProc(self, list(extra))
        p.model, p.cwd = model, cwd
        self.procs.append(p)
        self.seen["extra"] = list(extra)
        self.seen["settings"] = json.loads(open(extra[extra.index("--settings") + 1]).read())
        self.seen["system"] = extra[extra.index("--append-system-prompt") + 1]
        p.emit({"type": "system", "subtype": "init", "session_id": extra[1]})
        return p

    def cfg(self, proc):
        return json.loads(open(proc.argv[proc.argv.index("--mcp-config") + 1]).read())["mcpServers"]["pp"]

    async def rpc(self, proc, name, args):
        cfg = self.cfg(proc)
        async with aiohttp.ClientSession(headers=cfg["headers"]) as s:
            if "tools" not in self.seen:
                async with s.post(cfg["url"], json={"jsonrpc": "2.0", "id": 0, "method": "tools/list"}) as r:
                    self.seen["tools"] = [t["name"] for t in (await r.json())["result"]["tools"]]
            async with s.post(cfg["url"], json={"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                                "params": {"name": name, "arguments": args}}) as r:
                out = (await r.json())["result"]
                self.seen.setdefault("results", []).append(out)
                return out

    async def on_line(self, proc, msg):
        if msg.get("type") == "control_request":
            proc.interrupted = True
            return
        if msg.get("type") != "user":
            return
        text = msg["message"]["content"]
        self.messages.append(text)
        n = len(self.messages)
        proc.emit({"type": "user", "isReplay": True, "message": {"role": "user", "content": text}})
        if getattr(proc, "busy", False):
            return                              # folded into the running turn, as Claude Code does
        proc.busy = True
        try:
            await self.before(proc, text)
            if (proc.model, n) in self.exhaust_on:
                proc.emit({"type": "result", "subtype": "success", "is_error": True,
                           "result": "Claude usage limit reached"})
                return
            for i, step in enumerate(self.script(text, n)):
                if getattr(proc, "interrupted", False):
                    break
                kind = step[0]
                if kind == "tool":
                    proc.emit({"type": "assistant", "parent_tool_use_id": None, "message": {"content": [
                        {"type": "tool_use", "id": f"m{n}{i}", "name": f"mcp__pp__{step[1]}", "input": step[2]}]}})
                    out = await self.rpc(proc, step[1], step[2])
                    proc.emit({"type": "user", "message": {"content": [
                        {"type": "tool_result", "tool_use_id": f"m{n}{i}", "content": out["content"]}]}})
                elif kind == "builtin":
                    proc.emit({"type": "assistant", "parent_tool_use_id": None, "message": {"content": [
                        {"type": "tool_use", "id": f"b{n}{i}", "name": step[1], "input": step[2]}]}})
                    proc.emit({"type": "user", "message": {"content": [
                        {"type": "tool_result", "tool_use_id": f"b{n}{i}", "content": step[3], "is_error": step[4]}]}})
                elif kind == "text":
                    proc.emit({"type": "assistant", "parent_tool_use_id": None,
                               "message": {"content": [{"type": "text", "text": step[1]}]}})
                elif kind == "sleep":
                    await asyncio.sleep(step[1])
                elif kind == "hold":
                    await step[1].wait()
                elif kind == "die":
                    proc.exit(1, step[1])
                    return
            proc.emit({"type": "result", "subtype": "success", "is_error": False, "result": ""})
        finally:
            proc.busy = False


async def echo(ctx, args):
    return ChatToolResult(True, f"echoed {args.get('x')}", {"x": args.get("x")})


ECHO = ChatTool("echo_tool", "Echo for tests.", {"type": "object", "properties": {"x": {"type": "string"}}}, echo)


def service(tmp_path):
    svc = ChatService(lambda: ChatToolContext(printers=Printers(), executor=None), store=ThreadStore(tmp_path / "t"))
    svc.registry = lambda developer=False: ChatToolRegistry([ECHO, *[t for t in __import__(
        "printerpilot_hub.chat.printer_tools", fromlist=["TOOLS"]).TOOLS if t.name == "ask_the_customer"]])
    return svc


async def run(svc, provider, msg="hello", thread=None):
    t = thread or svc.threads.create()
    job = svc.start(t, msg, provider)
    await asyncio.wait_for(job.task, 10)
    return job, svc.thread(t.id)


@pytest.fixture
async def svc(tmp_path):
    s = service(tmp_path)
    yield s
    await s.shutdown()


# ---- which engine ------------------------------------------------------------------------------------------------
def test_engine_is_off_unless_switched_on_and_only_for_local_claude(monkeypatch):
    """With the customer switch OFF (it is ON by default), only the owner's file turns it on.
    MUTATION: return True from `engine_wanted` when the file is missing."""
    monkeypatch.setattr(agent_engine, "CUSTOMER_AGENT_CHAT", False)
    prov = object.__new__(ClaudeCLIProvider)
    assert agent_engine.engine_wanted(prov) is False
    switch_on()
    assert agent_engine.engine_wanted(prov) is True
    assert agent_engine.engine_wanted(object()) is False


# ---- a reference app tab's shape ----------------------------------------------------------------------------------------
async def test_a_tab_gets_owlkas_reach_and_the_gate_not_a_sandbox(svc):
    """Owlka's `HeadlessLaunch`: no --restricted, no --tools list, no --add-dir, no sandbox; every tool pre-approved with
    the gate in front of each one. MUTATION: put "--restricted" or "--tools" back, re-add the sandbox block, or drop Write
    from ALLOWED_TOOLS."""
    switch_on()
    p = FakeClaude(lambda m, n: [("tool", "submit_answer", {"text": "ok", "findings": []})])
    await run(svc, p)
    argv = p.procs[0].argv
    for banned in ("--restricted", "--tools", "--add-dir", "--system-prompt"):
        assert banned not in argv, banned
    assert argv[argv.index("--setting-sources") + 1] == "", "user and project settings must not load (Owlka's gated runs)"
    allowed = argv[argv.index("--allowedTools") + 1].split(",")
    assert {"Bash", "Write", "Edit", "Read", "WebFetch", "WebSearch", "Task", "TodoWrite", "mcp__pp"} <= set(allowed)
    settings = json.loads(open(argv[argv.index("--settings") + 1]).read())
    assert "sandbox" not in settings
    pre = settings["hooks"]["PreToolUse"]
    assert pre[0]["matcher"] == "WebFetch|Bash|mcp__.*" and "printer_host_hook.py" in pre[0]["hooks"][0]["command"]
    assert pre[1]["matcher"] == ".*" and "hook --turn" in pre[1]["hooks"][0]["command"], "Owlka's judge on every tool"
    assert p.procs[0].cwd == str(paths.printerpilot_folder())
    system = argv[argv.index("--append-system-prompt") + 1]
    assert session_mod.RATIONALE_NUDGE in system and session_mod.TODO_NUDGE in system
    assert "Reply with ONE JSON object" not in system


async def test_the_session_is_kept_and_remembers_across_messages(svc):
    """One process, one Claude session, for a whole conversation. MUTATION: close the process at the end of each job."""
    switch_on()
    p = FakeClaude(lambda m, n: [("text", f"answer {n}")])
    t = svc.threads.create()
    j1, _ = await run(svc, p, "remember PELICAN", t)
    j2, th = await run(svc, p, "what word?", t)
    assert len(p.procs) == 1, "a second message must go to the SAME live session, not a new process"
    assert j1.result["text"] == "answer 1" and j2.result["text"] == "answer 2"
    sid = p.procs[0].argv[p.procs[0].argv.index("--session-id") + 1]
    assert th.session_id == sid and th.session_started


async def test_a_closed_session_is_resumed_not_restarted(svc):
    """An idle process is closed; the next message resumes the SAME session id. MUTATION: pass --session-id on resume."""
    switch_on()
    p = FakeClaude(lambda m, n: [("text", "ok")])
    t = svc.threads.create()
    await run(svc, p, "one", t)
    sid = t.session_id
    await svc.sessions[t.id].close()
    await run(svc, p, "two", t)
    assert len(p.procs) == 2
    argv = p.procs[1].argv
    assert "--session-id" not in argv and argv[argv.index("--resume") + 1] == sid


async def test_tools_over_real_mcp_and_submit_answer_with_findings(svc):
    """MUTATION: drop `thread.say(ROLE_TOOL, ...)` in `TurnMcp.call`, or the submit branch of `SessionMcp.call`."""
    switch_on()
    p = FakeClaude(lambda m, n: [("tool", "echo_tool", {"x": "hi"}),
                                 ("tool", "submit_answer", {"text": "Done: hi.",
                                                            "findings": [{"claim": "c", "basis": "inferred", "from": []}]})])
    job, thread = await run(svc, p)
    assert job.state == "done" and job.result["text"] == "Done: hi."
    assert len(job.result["findings"]) == 1
    assert any(t.tool == "echo_tool" for t in thread.turns)


async def test_no_per_turn_tool_cap(svc):
    """A reference app tab has no cap on tool calls. MUTATION: stop resetting `calls` in `SessionMcp.call`."""
    switch_on()
    steps = [("tool", "echo_tool", {"x": str(i)}) for i in range(mcp_turn.MAX_TOOL_CALLS + 5)]
    p = FakeClaude(lambda m, n: steps + [("text", "all done")])
    job, thread = await run(svc, p)
    assert job.state == "done" and sum(1 for t in thread.turns if t.tool == "echo_tool") == len(steps)


async def test_builtin_steps_and_progress_show_as_they_happen(svc):
    """Shell, web and file steps are listed, a refusal as a refusal, and prose before a step is a progress message.
    MUTATION: drop `_flush_progress` in `_tool_started`, or `thread.say` in `_tool_done`."""
    switch_on()
    p = FakeClaude(lambda m, n: [("text", "Let me look at the folder first."),
                                 ("builtin", "Bash", {"command": "ls", "description": "List the folder"}, "a.stl", False),
                                 ("builtin", "Bash", {"command": "rm -rf ~"}, "PreToolUse hook denied: no", True),
                                 ("text", "There is one model, a.stl.")])
    job, thread = await run(svc, p)
    assert job.result["text"] == "There is one model, a.stl."
    progress = [t for t in thread.turns if (t.payload or {}).get("kind") == "progress"]
    assert progress and progress[0].text == "Let me look at the folder first."
    tools = [t.text for t in thread.turns if t.role == "tool"]
    assert tools[0].startswith("Ran: Bash: List the folder")
    assert tools[1].startswith("Refused by the safety check: Bash: rm -rf ~")
    assert [s["state"] for s in job.steps] == ["done", "refused"]


async def test_a_follow_up_while_busy_joins_the_running_session_and_job(svc):
    """The reference app: a message sent while busy goes straight into the same session. It is saved first, and the job ends
    only when every message is answered. MUTATION: raise ChatBusy for a busy session in `ChatService.start`, or end the
    job at the first `result` regardless of `unconsumed`."""
    switch_on()
    go = asyncio.Event()
    p = FakeClaude(lambda m, n: [("hold", go), ("text", "answered both")] if n == 1 else [])
    t = svc.threads.create()
    job = svc.start(t, "first", p)
    for _ in range(100):
        if p.messages:
            break
        await asyncio.sleep(0.01)
    j2 = svc.start(svc.thread(t.id), "and also this", p)
    assert j2 is job, "a follow-up joins the running job"
    assert any(x.text == "and also this" for x in svc.thread(t.id).turns), "saved before it is written"
    for _ in range(100):
        if len(p.messages) == 2:
            break
        await asyncio.sleep(0.01)
    assert "and also this" in p.messages[1] and len(p.procs) == 1
    assert job.state == "running"
    go.set()
    await asyncio.wait_for(job.task, 5)
    assert job.state == "done" and job.result["text"] == "answered both"


async def test_stop_interrupts_and_the_job_ends(svc):
    """The reference app's Stop: the interrupt control request, then the job ends saying so. MUTATION: drop the write in
    `interrupt`."""
    switch_on()
    go = asyncio.Event()
    p = FakeClaude(lambda m, n: [("hold", go)])
    t = svc.threads.create()
    job = svc.start(t, "long task", p)
    for _ in range(100):
        if p.messages:
            break
        await asyncio.sleep(0.01)
    stopped = await svc.stop(t.id)
    assert stopped is job
    assert any(l.get("type") == "control_request" and l["request"]["subtype"] == "interrupt" for l in p.procs[0].lines)
    go.set()
    await asyncio.wait_for(job.task, 5)
    assert job.state == "done" and job.result["text"] == session_mod.STOPPED_TEXT
    assert await svc.stop(t.id) is None, "nothing left to stop"


async def test_a_process_that_dies_mid_turn_is_resumed_and_the_turn_finishes(svc):
    """Only `claude` died (the hub did not), so the SAME job carries on in the same session instead
    of failing and waiting for the person to write again. MUTATION: drop `await self._revive()` from `_on_exit`."""
    switch_on()
    p = FakeClaude(lambda m, n: [("die", "segfault")] if n == 1 else [("text", "back")])
    t = svc.threads.create()
    job, th = await run(svc, p, "go", t)
    assert job.state == "done" and job.result["text"] == "back", (job.state, job.result)
    assert len(p.procs) == 2 and p.procs[1].argv[p.procs[1].argv.index("--resume") + 1] == th.session_id
    assert p.messages[1] == session_mod.REVIVE_NOTE, "it is told it was stopped and to check before repeating"
    assert [x.text for x in th.turns if x.role == "customer"] == ["go"], "the note is not the person's message"


async def test_a_process_that_keeps_dying_ends_the_job_and_the_next_message_resumes(svc):
    """Never `running` with nothing behind it, and never a revive loop: after MAX_REVIVES the job fails plainly.
    MUTATION: drop the `self.revives >= MAX_REVIVES` bound in `_revive`, or return early from `_on_exit`."""
    switch_on()
    deaths = session_mod.MAX_REVIVES + 1
    p = FakeClaude(lambda m, n: [("die", "segfault")] if n <= deaths else [("text", "back")])
    t = svc.threads.create()
    job, th = await run(svc, p, "go", t)
    assert job.state == "failed" and "stopped unexpectedly" in job.result["text"]
    assert th.status != "running" and len(p.procs) == deaths
    j2, _ = await run(svc, p, "again", t)
    assert j2.result["text"] == "back" and "--resume" in p.procs[-1].argv


async def test_running_out_of_allowance_moves_down_the_ladder_in_the_same_session(svc):
    """MUTATION: drop the `is_exhausted` branch in `_on_result`."""
    switch_on()
    p = FakeClaude(lambda m, n: [("text", "done on sonnet")])
    p.exhaust_on = {("opus", 1)}
    job, th = await run(svc, p)
    assert job.result["text"] == "done on sonnet"
    assert [x.model for x in p.procs] == ["opus", "sonnet"]
    assert "--resume" in p.procs[1].argv and p.procs[1].argv[p.procs[1].argv.index("--resume") + 1] == th.session_id


async def test_an_old_conversation_brings_its_history_into_its_first_session(svc):
    """A conversation from before tabs were sessions forgets nothing. MUTATION: drop `history` in `run_turn`."""
    switch_on()
    t = svc.threads.create()
    t.say("customer", "my SV08 has a 0.6 nozzle")
    t.say("assistant", "Noted.")
    svc.threads.save(t)
    p = FakeClaude(lambda m, n: [("text", "ok")])
    await run(svc, p, "what nozzle?", t)
    sent = p.messages[0]
    assert sent.startswith("what nozzle?")
    assert "conversation_before_this_session" in sent and "0.6 nozzle" in sent
    await run(svc, p, "and now?", t)
    assert "conversation_before_this_session" not in p.messages[1], "history goes once, the session remembers after"


async def test_a_tab_working_when_the_hub_stopped_carries_on_after_restart(tmp_path):
    """A deploy restarts the hub and its children; the tab resumes its own session with one combined note. MUTATION:
    return 0 from `resume_interrupted`, or start the resumed tab with --session-id."""
    switch_on()
    store = ThreadStore(tmp_path / "t")
    t = store.create()
    t.say("customer", "research five hotends")
    t.status, t.session_id, t.session_started = "running", "11111111-2222-4333-8444-555555555555", True
    store.save(t)
    svc = service(tmp_path)
    p = FakeClaude(lambda m, n: [("text", "Finished the report.")])
    try:
        assert await svc.resume_interrupted(p) == 1
        job = next(iter(svc.jobs.values()))
        await asyncio.wait_for(job.task, 5)
        assert job.result["text"] == "Finished the report."
        argv = p.procs[0].argv
        assert argv[argv.index("--resume") + 1] == t.session_id
        assert p.messages[0].startswith(session_mod.RESTARTED_NOTE) and "research five hotends" in p.messages[0]
        assert sum(1 for x in svc.thread(t.id).turns if x.role == "customer") == 1, "the note is not the customer's"
    finally:
        await svc.shutdown()


async def test_an_old_stopped_tab_is_not_resumed(tmp_path):
    switch_on()
    store = ThreadStore(tmp_path / "t")
    t = store.create()
    t.status, t.session_id, t.session_started = "running", "11111111-2222-4333-8444-555555555555", True
    t.updated = 1.0
    store.save(t)
    svc = service(tmp_path)
    assert await svc.resume_interrupted(FakeClaude()) == 0
    assert svc.thread(t.id).status == "interrupted"


def test_the_sign_in_folders_own_hooks_come_along_without_owlkas_gate(tmp_path):
    """On the user's Mini the sign-in folder is Owlka's: its printer-safety, merge and review hooks run in a PrinterPilot tab too;
    Owlka's own gate (which refuses headless calls it cannot identify) does not. MUTATION: return [] or keep every hook."""
    (tmp_path / "settings.json").write_text(json.dumps({"hooks": {"PreToolUse": [
        {"matcher": "*", "hooks": [{"type": "command", "command": "'/Applications/Owlka.app/Contents/MacOS/owlka-gate1-hook'"}]},
        {"matcher": "Bash", "hooks": [{"type": "command", "command": "bash ~/.claude/hooks/printer-safety-check.sh"}]}]}}))
    hooks = session_mod._signin_hooks(str(tmp_path))
    assert len(hooks) == 1 and "printer-safety-check.sh" in json.dumps(hooks)
    assert session_mod._signin_hooks(str(tmp_path / "missing")) == []


def test_a_windows_tab_has_the_shell_as_an_owlka_tab_does():
    """Measured on a real Windows runner (desktop-windows.yml `tab`). MUTATION: return False from windows_shell_measured."""
    assert "Bash" in session_mod.allowed_tools("darwin").split(",")
    win = session_mod.allowed_tools("win32").split(",")
    assert "Bash" in win and "PowerShell" in win and "Write" in win and "mcp__pp" in win


def test_a_silent_session_counts_as_stalled_only_with_nothing_in_flight():
    """A long tool, a reviewer's hook or a card wait is not a stall. MUTATION: drop the in-flight or hook check."""
    s = session_mod.ClaudeSession.__new__(session_mod.ClaudeSession)
    s.job, s.in_flight, s.hook_running, s.last_output = object(), {}, 0, 0.0
    s.proc = type("P", (), {"returncode": None})()
    assert s.stalled(session_mod.STALL_S + 1)
    s.in_flight = {"x": {}}
    assert not s.stalled(session_mod.STALL_S + 1)
    s.in_flight, s.hook_running = {}, 1
    assert not s.stalled(session_mod.STALL_S + 1)


async def test_a_message_to_a_tab_idle_for_hours_is_not_ended_as_silent(svc, monkeypatch):
    """The tab's process had sat alive since its 19:51 reply (its MCP servers keep `has_children` true, so it is never
    idle-closed). His next message was ended by the watch 2.5 s after it was written, as "it said nothing for 20 minutes": the
    stall clock was still at the last reply, hours old, and Claude Code had not yet taken the message in (its transcript has no
    trace of it), so nothing it printed had moved the clock.
    MUTATION: drop the `last_output` reset in `ClaudeSession._begin`."""
    from claude_tab import session as tab_session
    switch_on()
    monkeypatch.setattr(tab_session, "WATCH_EVERY_S", 0.02)
    go = asyncio.Event()

    class SlowToTakeIn(FakeClaude):
        async def on_line(self, proc, msg):
            if msg.get("type") == "user" and self.messages:
                await asyncio.sleep(0.3)             # the second message: Claude Code has not echoed it yet
            await super().on_line(proc, msg)

    p = SlowToTakeIn(lambda m, n: [("text", "first answer")] if n == 1 else [("hold", go), ("text", "second answer")])
    t = svc.threads.create()
    await run(svc, p, "one", t)
    s = svc.sessions[t.id]
    assert s.alive and not s.busy
    s.last_output -= 4 * 3600                    # the tab sat idle, alive, for hours after its last reply
    job = svc.start(svc.thread(t.id), "Turn it over is an odd phrase", p)
    await asyncio.sleep(0.15)                     # several watch passes before Claude Code says anything
    assert job.state == "running" and s.alive, "a message seconds old was ended as a 20-minute silence"
    for _ in range(100):
        if len(p.messages) == 2:
            break
        await asyncio.sleep(0.01)
    assert job.state == "running" and s.alive
    go.set()
    await asyncio.wait_for(job.task, 5)
    assert job.state == "done" and job.result["text"] == "second answer"
    assert len(p.procs) == 1


async def test_the_mcp_server_refuses_a_caller_without_its_token(tmp_path):
    """MUTATION: drop the Authorization check in `TurnMcp._post`."""
    from printerpilot_hub.chat.thread import Thread
    from types import SimpleNamespace
    m = mcp_turn.TurnMcp(ChatToolRegistry([ECHO]), ChatToolContext(printers=Printers(), executor=None),
                         Thread.__new__(Thread), SimpleNamespace(steps=[], note=""), lambda t: None)
    url = await m.start()
    try:
        async with aiohttp.ClientSession() as s:
            for hdr in ({}, {"Authorization": "Bearer wrong"}):
                async with s.post(url, json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, headers=hdr) as r:
                    assert r.status == 401
    finally:
        await m.stop()


async def test_with_the_engine_off_the_step_loop_still_runs(tmp_path, monkeypatch):
    """MUTATION: call `run_turn` without checking `engine_wanted` in runner.py."""
    monkeypatch.setattr(agent_engine, "CUSTOMER_AGENT_CHAT", False)

    class StepOnly(ClaudeCLIProvider):
        def __init__(self):
            pass

        async def complete_json(self, system, user, schema, *, max_tokens=2048):
            return {"note": "", "tool_calls": [], "answer": {"text": "step loop", "findings": []}, "question": None}

        async def open_session(self, **k):
            raise AssertionError("session used while switched off")
    job, _ = await run(service(tmp_path), StepOnly())
    assert job.state == "done" and job.result["text"] == "step loop"


async def test_a_follow_up_sent_while_the_answer_is_being_published_gets_its_own_reply(svc):
    """Review finding: a message written while `_finish` awaits the answer's budget check must not lose its reply.
    MUTATION: drop the `if self.unconsumed` hand-off at the top of `ClaudeSession._end`."""
    switch_on()
    p = FakeClaude(lambda m, n: [("text", f"reply {n}")])
    t = svc.threads.create()
    real = svc._answer_now
    sent = {}

    async def slow(job, thread, obs, ctx, ans):
        if not sent:
            sent["job"] = svc.start(svc.thread(t.id), "one more thing", p)
            for _ in range(200):
                if len(p.messages) == 2:
                    break
                await asyncio.sleep(0.01)
        return await real(job, thread, obs, ctx, ans)
    svc._answer_now = slow
    job = svc.start(t, "first", p)
    await asyncio.wait_for(job.task, 5)
    assert job.result["text"] == "reply 1"
    th = svc.thread(t.id)
    for _ in range(300):
        if any(x.text == "reply 2" for x in th.turns):
            break
        await asyncio.sleep(0.01)
    assert any(x.role == "assistant" and x.text == "reply 2" for x in th.turns), "the follow-up's reply was dropped"


async def test_a_message_that_lands_as_an_idle_session_closes_is_still_answered(svc):
    """Review finding. MUTATION: return from `_on_exit` whenever `closing` is set."""
    switch_on()
    p = FakeClaude(lambda m, n: [("text", f"reply {n}")])
    t = svc.threads.create()
    await run(svc, p, "first", t)
    s = svc.sessions[t.id]
    from printerpilot_hub.chat.runner import ChatJob
    job = ChatJob("jx", t.id, 0.0)
    svc.jobs[job.id] = job
    s._begin(job)
    s.unconsumed.append("raced message")
    await s.close()                               # the idle watch closing it as the message arrived
    for _ in range(300):
        if job.state != "queued" and s.job is None:
            break
        await asyncio.sleep(0.01)
    assert len(p.procs) == 2 and "--resume" in p.procs[1].argv
    assert job.result and job.result["text"] == "reply 2"


async def test_a_live_tab_reads_live_between_messages(svc):
    """The thread is read from disk once its job ends; it must still say its process is alive. MUTATION: drop
    `_mark_live` from `ChatService.thread`."""
    switch_on()
    p = FakeClaude(lambda m, n: [("text", "ok")])
    t = svc.threads.create()
    await run(svc, p, "hi", t)
    assert svc.thread(t.id).to_dict(full=False)["session"] == "live"
    assert [x.to_dict(full=False)["session"] for x in svc.list() if x.id == t.id] == ["live"]
    await svc.sessions[t.id].close()
    assert svc.thread(t.id).to_dict(full=False)["session"] == "resting"


async def test_a_turn_the_session_starts_by_itself_is_shown(svc):
    """A background shell finishes after the reply; Claude Code wakes the session, which carries on with no new message
    from the customer. Its answer must reach the conversation. MUTATION: drop the `self.job is None` branch for
    assistant events in `ClaudeSession._on_event`."""
    switch_on()
    p = FakeClaude(lambda m, n: [("text", "Started it in the background; I will write the file when it finishes.")])
    t = svc.threads.create()
    await run(svc, p, "go", t)
    proc = p.procs[0]
    proc.emit({"type": "system", "subtype": "task_notification"})
    proc.emit({"type": "assistant", "parent_tool_use_id": None, "message": {"content": [
        {"type": "tool_use", "id": "w1", "name": "Write", "input": {"file_path": "/tmp/x.txt"}}]}})
    proc.emit({"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "w1", "content": "ok"}]}})
    proc.emit({"type": "assistant", "parent_tool_use_id": None,
               "message": {"content": [{"type": "text", "text": "The file is written."}]}})
    proc.emit({"type": "result", "subtype": "success", "is_error": False, "result": ""})
    for _ in range(300):
        th = svc.thread(t.id)
        if any(x.text == "The file is written." for x in th.turns) and th.status == "idle":
            break
        await asyncio.sleep(0.01)
    assert any(x.role == "assistant" and x.text == "The file is written." for x in th.turns)
    assert any(x.text.startswith("Ran: Write") for x in th.turns)
    assert svc.thread(t.id).status == "idle"


def test_claude_codes_own_how_to_advice_is_not_called_a_safety_refusal():
    assert not session_mod._was_refused("<tool_use_error>Blocked: sleep 45 followed by: echo x</tool_use_error>")
    assert session_mod._was_refused("PreToolUse:Bash hook error: denied")


async def test_a_tab_working_when_the_hub_shuts_down_stays_resumable(tmp_path):
    """The hub stopping (a deploy) cancels the turn's loop; the conversation must stay `running` on disk so the next start
    resumes it. MUTATION: drop the `if not self._stopping` guard in `_run`'s CancelledError branch."""
    switch_on()
    go = asyncio.Event()
    svc = service(tmp_path)
    p = FakeClaude(lambda m, n: [("hold", go)])
    t = svc.threads.create()
    job = svc.start(t, "long task", p)
    for _ in range(100):
        if p.messages:
            break
        await asyncio.sleep(0.01)
    await svc.shutdown()
    job.task.cancel()                     # what the event loop does to pending tasks as the hub stops
    with pytest.raises(asyncio.CancelledError):
        await job.task
    on_disk = ThreadStore(tmp_path / "t").get(t.id)
    assert on_disk.status == "running" and on_disk.session_started
    svc2 = service(tmp_path)
    p2 = FakeClaude(lambda m, n: [("text", "carried on")])
    try:
        assert await svc2.resume_interrupted(p2) == 1
    finally:
        await svc2.shutdown()


async def test_the_hub_says_when_a_restart_would_cut_a_tab_off(svc):
    """devd waits for this before restarting the hub. MUTATION: return quiet regardless in `ChatService.quiet`."""
    switch_on()
    go = asyncio.Event()
    p = FakeClaude(lambda m, n: [("hold", go)])
    t = svc.threads.create()
    job = svc.start(t, "long task", p)
    for _ in range(100):
        if p.messages:
            break
        await asyncio.sleep(0.01)
    q = await svc.quiet()
    assert q["quiet"] is False and q["busy"][0]["thread_id"] == t.id
    go.set()
    await asyncio.wait_for(job.task, 5)
    assert (await svc.quiet())["quiet"] is True


async def test_the_hubs_own_tools_write_into_the_live_thread_in_a_later_job(svc):
    """Between jobs the thread is re-read from disk as a new object; the MCP server must follow it, or the hub's own tools'
    steps and measurements land in a stale copy (found proving the held card live).
    MUTATION: drop `self.mcp.thread = thread` in `ClaudeSession._bind`."""
    switch_on()
    p = FakeClaude(lambda m, n: [("tool", "echo_tool", {"x": str(n)}), ("text", f"ok {n}")])
    t = svc.threads.create()
    await run(svc, p, "one", t)
    fresh = svc.thread(t.id)                     # read from disk, as the route does: a NEW object
    assert fresh is not t
    await run(svc, p, "two", fresh)
    th = svc.threads.get(t.id)
    assert [x.text for x in th.turns if x.tool == "echo_tool"] == ["echoed 1", "echoed 2"]
