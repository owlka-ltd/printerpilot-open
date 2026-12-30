"""The shared tab engine (hub/claude_tab) driven by a product that is NOT PrinterPilot: a toy with its own MCP server name,
words, folders and an account switch. Proves the seams are real seams and the engine imports no product.
MUTATION lines say what to break to see each test fail."""
import asyncio
import json
import subprocess
import sys
from pathlib import Path

import aiohttp
import pytest

from claude_tab import gate, mcp, session as S, service as V, tools as T
from claude_tab.thread import ThreadStore


class Stdin:
    def __init__(self, proc):
        self.proc = proc

    def write(self, b):
        for line in b.decode().splitlines():
            asyncio.get_event_loop().create_task(self.proc.provider.on_line(self.proc, json.loads(line)))

    async def drain(self):
        return None

    def close(self):
        self.proc.exit(0)


class Proc:
    def __init__(self, provider, argv, env_note):
        self.provider, self.argv, self.env_note = provider, argv, env_note
        self.stdout, self.stderr = asyncio.StreamReader(), asyncio.StreamReader()
        self.stdin = Stdin(self)
        self.returncode, self.pid = None, 2 ** 22 + 99
        self._exit = asyncio.Event()

    def emit(self, ev):
        if self.returncode is None:
            self.stdout.feed_data((json.dumps(ev) + "\n").encode())

    def exit(self, code=0):
        if self.returncode is None:
            self.returncode = code
            self.stdout.feed_eof()
            self.stderr.feed_eof()
            self._exit.set()

    def kill(self):
        self.exit(-9)

    async def wait(self):
        await self._exit.wait()
        return self.returncode


class Provider:
    model = "opus"

    def __init__(self, script):
        self.script, self.procs, self.messages, self.account = script, [], [], "first"

    async def open_session(self, *, model, extra, cwd):
        p = Proc(self, list(extra), self.account)
        p.model = model
        self.procs.append(p)
        p.emit({"type": "system", "subtype": "init"})
        return p

    async def rpc(self, proc, name, args):
        cfg = json.loads(open(proc.argv[proc.argv.index("--mcp-config") + 1]).read())["mcpServers"]["toy"]
        async with aiohttp.ClientSession(headers=cfg["headers"]) as s:
            async with s.post(cfg["url"], json={"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                                "params": {"name": name, "arguments": args}}) as r:
                return (await r.json())["result"]

    async def on_line(self, proc, msg):
        if msg.get("type") != "user":
            return
        text = msg["message"]["content"]
        self.messages.append((proc.env_note, text))
        proc.emit({"type": "user", "isReplay": True, "message": {"role": "user", "content": text}})
        await self.script(self, proc, text)


class Toy(S.ClaudeSession):
    PRODUCT = "Toy"

    class MCP_CLASS(mcp.SessionMcp):
        server_name, product, person = "toy", "Toy", "the family"

    def gate_folder(self, thread_id):
        return gate.thread_dir(self.service.base / "gate", thread_id)

    def gate_ready(self, claude):
        import threading
        self.service.gate_threads.append(threading.current_thread() is threading.main_thread())
        return gate.Ready(True, "/bin/true")

    def write_settings_for(self, d, ready, claude):
        p = d / "settings.json"
        p.write_text(json.dumps({"hooks": {"PreToolUse": [gate.hook_entry(ready.binary, self.gdir, claude,
                                                                           extra_args=("--own-mcp", "toy"))]}}))
        return p

    def work_dir(self):
        return self.service.base / "home"

    def session_folder(self):
        return self.service.base / "sessions" / self.thread.id

    async def next_account(self):
        if self.provider.account == "first":
            self.provider.account = "second"
            return True
        return False


async def _echo(ctx, args):
    return T.ToolResult(True, "echoed " + args["word"])


class ToySvc(V.TabService):
    product = "Toy"
    context_tag = "toy_context"
    session_class = Toy

    def __init__(self, base):
        self.base = base
        self.gate_threads = []
        super().__init__(lambda: type("Ctx", (), {})(), ThreadStore(base / "threads"))

    def registry(self, **kw):
        return T.Registry([T.Tool("echo", "Echo a word.", {"type": "object", "properties": {"word": {"type": "string"}},
                                                         "required": ["word"]}, _echo)])

    async def context_for(self, session, message):
        return {"family": "the Toys"}


async def _job_done(svc, job, timeout=10):
    for _ in range(int(timeout / 0.02)):
        if job.state != V.RUNNING and job.state != V.QUEUED:
            return job
        await asyncio.sleep(0.02)
    raise AssertionError(f"job still {job.state}")


@pytest.fixture
def base(tmp_path):
    return tmp_path


async def test_a_toy_product_gets_a_tab_with_its_own_context_and_tools(base):
    """MUTATION: hard-code `mcp__pp__` in `_tool_started`, or `<printerpilot_context>` in `message_for`."""
    async def script(prov, proc, text):
        if "echo" in text:
            out = await prov.rpc(proc, "echo", {"word": "hello"})
            assert not out["isError"] and "echoed hello" in out["content"][0]["text"]
        proc.emit({"type": "assistant", "message": {"content": [{"type": "text", "text": "Answer: " + text[:5]}]}})
        proc.emit({"type": "result", "is_error": False, "result": ""})

    prov, svc = Provider(script), ToySvc(base)
    t = svc.threads.create()
    try:
        job = await _job_done(svc, svc.start(t, "echo please", prov, who="Robin"))
        assert job.state == V.DONE and job.result["text"].startswith("Answer:")
        argv = prov.procs[0].argv
        assert "--session-id" in argv and argv[argv.index("--allowedTools") + 1].endswith("mcp__toy")
        assert "<toy_context>" in prov.messages[0][1] and "the Toys" in prov.messages[0][1]
        assert "--own-mcp" in json.dumps(json.loads(open(argv[argv.index("--settings") + 1]).read()))
        turns = svc.thread(t.id).turns
        assert turns[0].payload.get("who") == "Robin"
        assert any(x.tool == "echo" and "echoed hello" in x.text for x in turns)
        job2 = await _job_done(svc, svc.start(svc.thread(t.id), "second", prov))
        assert job2.state == V.DONE and len(prov.procs) == 1, "a follow-up goes to the SAME live session"
    finally:
        await svc.shutdown()


async def test_out_of_allowance_switches_account_first_then_resumes_the_same_session(base):
    """MUTATION: drop `_switch_account` from `_on_result` -> the ladder moves the model instead."""
    async def script(prov, proc, text):
        if proc.env_note == "first":
            proc.emit({"type": "result", "is_error": True, "result": "You've hit your weekly limit · resets 1am"})
            return
        proc.emit({"type": "assistant", "message": {"content": [{"type": "text", "text": "done on " + proc.env_note}]}})
        proc.emit({"type": "result", "is_error": False, "result": ""})

    prov, svc = Provider(script), ToySvc(base)
    t = svc.threads.create()
    try:
        job = await _job_done(svc, svc.start(t, "hi", prov))
        assert job.result["text"] == "done on second"
        assert len(prov.procs) == 2 and "--resume" in prov.procs[1].argv
        assert prov.procs[1].model == "opus", "the account switches before the model moves down"
    finally:
        await svc.shutdown()


async def test_a_late_approve_in_owlka_resumes_the_conversation_with_the_exact_step(base, tmp_path, monkeypatch):
    """The user answered after the gate's hold: the next watch round gives the idle conversation a turn naming the exact step, says
    so in the chat, and (the stand-in claude never re-runs it) then says it was approved but not run.
    MUTATION: make `owlka_resume` return False -> no turn, red. Save the resume text as the person's words -> red."""
    from owlka_fake import FakeOwlka
    f = FakeOwlka(tmp_path)

    async def script(prov, proc, text):
        proc.emit({"type": "assistant", "message": {"content": [{"type": "text", "text": "ok"}]}})
        proc.emit({"type": "result", "is_error": False, "result": ""})

    prov, svc = Provider(script), ToySvc(base)
    svc.gate_base = lambda: base / "gate"
    svc.owlka = lambda: __import__("claude_tab.owlka_cards", fromlist=["Owlka"]).Owlka(url=f.url, token=f.token)
    t = svc.threads.create()
    try:
        await _job_done(svc, svc.start(t, "hello", prov))
        d = gate.thread_dir(base / "gate", t.id)
        _, ans = f.post({"gate_key": "hook:k", "conversation_id": "toy-chat:x", "options": [
            {"number": 1, "role": "approve"}, {"number": 2, "role": "deny"}]})
        (d / "asks").mkdir()
        (d / "asks" / f"{ans['ask_id']}.json").write_text(json.dumps({
            "ask_id": ans["ask_id"], "tool": "Bash", "tool_input": {"command": "rm build/old.log"}, "state": "pending",
            "title": "Delete an old log", "hold_until": 0, "created": 1}))
        assert svc.thread(t.id).activity["owlka_waiting"][0]["title"] == "Delete an old log"
        f.answer(ans["ask_id"], True)
        await svc.owlka_round()
        job = next(j for j in svc.jobs.values() if j.who == "Owlka")
        await _job_done(svc, job)
        assert "rm build/old.log" in prov.messages[-1][1] and "[Owlka] the owner approved" in prov.messages[-1][1]
        turns = svc.thread(t.id).turns
        assert not any(x.role == "customer" and "[Owlka]" in x.text for x in turns), "the app's words saved as his"
        assert any((x.payload or {}).get("event") == "approved" for x in turns)
        await asyncio.sleep(2.1)
        await svc.owlka_round()
        notes = [x.payload for x in svc.thread(t.id).turns if (x.payload or {}).get("kind") == "owlka"]
        assert notes[-1]["event"] == "approved_not_run" and "rm build/old.log" in notes[-1]["retry_text"]
        assert "owlka_waiting" not in svc.thread(t.id).activity
    finally:
        await svc.shutdown()
        f.close()


def test_the_engine_imports_no_product():
    """MUTATION: import anything from printerpilot_hub inside claude_tab."""
    code = ("import sys, claude_tab.session, claude_tab.service, claude_tab.mcp, claude_tab.gate, claude_tab.tools, "
            "claude_tab.owlka_cards; "
            "print([m for m in sys.modules if m.startswith('printerpilot_hub')])")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=str(Path(__file__).parents[1]))
    assert out.stdout.strip() == "[]", out.stdout + out.stderr


def test_check_args_refuses_plainly():
    sch = {"type": "object", "properties": {"n": {"type": "integer"}, "k": {"type": "string", "enum": ["a", "b"]}},
           "required": ["n"]}
    assert T.check_args(sch, {"n": 1}) == ""
    assert "required" in T.check_args(sch, {})
    assert "must be" in T.check_args(sch, {"n": "x"})
    assert "one of" in T.check_args(sch, {"n": 1, "k": "c"})
    assert "must be" in T.check_args(sch, {"n": True})


async def test_the_safety_check_self_test_runs_off_the_event_loop(base):
    """MUTATION: call gate_ready directly in `_spawn` (it is a subprocess; a slow one froze every tab)."""
    async def script(prov, proc, text):
        proc.emit({"type": "result", "is_error": False, "result": ""})
    prov, svc = Provider(script), ToySvc(base)
    t = svc.threads.create()
    try:
        await _job_done(svc, svc.start(t, "hi", prov))
        assert svc.gate_threads == [False]
    finally:
        await svc.shutdown()


def test_the_attachment_store_needs_a_folder_and_takes_a_photo(tmp_path):
    """The store is shared: a product names its folder. MUTATION: give claude_tab's store a default folder."""
    import base64 as b64
    from claude_tab.attachments import AttachmentStore
    with pytest.raises(ValueError):
        AttachmentStore().base
    st = AttachmentStore(tmp_path, free_bytes=lambda: 10 ** 12)
    png = b"\x89PNG\r\n\x1a\n" + b"\0" * 64
    a = st.begin("t1", "pic.png", len(png))
    st.add_chunk("t1", a["attachment_id"], 0, b64.b64encode(png).decode())
    done = st.complete("t1", a["attachment_id"])
    assert done["kind"] == "image" and st.path_of("t1", a["attachment_id"])[0].read_bytes() == png


# A stand-in for a tab's `claude`: its own process group, with an "MCP server" child IN that group (as Claude Code's
# stdio servers are), and on "bg" a detached child in a group of its own (as Claude Code starts every Bash command).
_STAND_IN = r'''
import subprocess, sys, time
mcp = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)", "stand-in-mcp-server"])
print(mcp.pid, flush=True)
for line in sys.stdin:
    if line.strip() == "bg":
        bg = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)", "stand-in-background-shell"],
                              start_new_session=True)
        print(bg.pid, flush=True)
'''


def _wait_for_children(pid, n):
    for _ in range(200):
        kids = S.osops.children(pid)
        if kids is not None and len(kids) >= n:
            return kids
        import time
        time.sleep(0.02)
    raise AssertionError(f"the stand-in never had {n} children")


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX processes")
def test_a_tabs_own_mcp_servers_are_not_background_work():
    """`has_children` ran `pgrep -g` on the tab's process group, which holds its stdio MCP servers (memory, Gmail, Drive,
    Calendar, link fetch on a live tab) and never its Bash commands (each in a group of its own). So it was ALWAYS true:
    no tab was ever idle-closed, and `/v1/chat/quiet` was busy while any tab lived, so `deploy-hub` waited for a quiet
    moment that never came. MUTATION: drop `self.is_mcp_server` from `ClaudeSession.has_children`."""
    claude = subprocess.Popen([sys.executable, "-c", _STAND_IN], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              text=True, start_new_session=True)
    try:
        mcp_pid = int(claude.stdout.readline())
        _wait_for_children(claude.pid, 1)
        s = S.ClaudeSession.__new__(S.ClaudeSession)
        s.proc, s.calls, s.mcp_pids = claude, {}, set()
        s.mcp_commands = S.mcp_command_lines({"mcpServers": {
            "x": {"type": "stdio", "command": sys.executable, "args": ["-c", "import time; time.sleep(120)",
                                                                       "stand-in-mcp-server"]},
            "pp": {"type": "http", "url": "http://127.0.0.1:1/mcp"}}})
        assert not s.has_children(), "the tab's own MCP server was counted as background work"
        s.mcp_commands = []                          # a wrapper that exec'd: known by the first-init snapshot instead
        s.mcp_pids = set(S.osops.children(claude.pid))
        assert mcp_pid in {k for k, _ in s.mcp_pids} and not s.has_children()
        claude.stdin.write("bg\n")
        claude.stdin.flush()
        bg_pid = int(claude.stdout.readline())
        _wait_for_children(claude.pid, 2)
        assert s.has_children(), "a background shell (in a process group of its own) was missed"
        S.osops.kill_tree(bg_pid)
        for _ in range(200):
            if not s.has_children():
                break
            import time
            time.sleep(0.02)
        assert not s.has_children(), "the background shell ended, so the tab is idle again"
        assert not asyncio.run(s.has_background_work())
        s.calls = {"toolu_1": {"agent": True, "background": True}}
        assert asyncio.run(s.has_background_work()), "a sub-agent launched into the background runs inside claude"
    finally:
        S.osops.kill_tree(claude.pid)
        claude.wait(10)


def test_cannot_tell_its_children_means_assume_work(monkeypatch):
    """Never kill work on a guess. MUTATION: return False when `ps` fails."""
    def boom(*a, **k):
        raise OSError("no ps")
    monkeypatch.setattr(S.osops, "run", boom)
    assert S.osops.children(12345) is None and S.osops.has_children(12345, lambda p, c: True)


def test_a_server_known_only_by_its_arguments_must_also_be_the_same_program():
    """MUTATION: drop the `_program` comparison in `runs_mcp_command`."""
    srv = S.mcp_command_lines({"mcpServers": {"g": {"command": "/usr/bin/python3", "args": ["-m", "gmail"]}}})
    assert S.runs_mcp_command("/opt/x/Python.app/Contents/MacOS/Python -m gmail", srv)
    assert not S.runs_mcp_command("/bin/zsh -c echo -m gmail", srv), "a shell whose line merely ENDS like a server"


async def test_background_agents_are_read_on_the_event_loop_never_a_worker_thread(base):
    """`calls` is mutated by the stream reader on the loop; reading it from `asyncio.to_thread` raced it ("dictionary
    changed size during iteration") and could fail a tab's start in `_make_room`. MUTATION: read `calls` inside
    `has_children` (which runs on a worker thread)."""
    import threading
    main = threading.current_thread()

    class LoopOnly(dict):
        def values(self):
            assert threading.current_thread() is main, "calls read off the event loop"
            return super().values()

        def items(self):
            assert threading.current_thread() is main, "calls read off the event loop"
            return super().items()

    s = S.ClaudeSession.__new__(S.ClaudeSession)
    s.proc = type("P", (), {"returncode": None, "pid": 2 ** 22 + 7})()
    s.mcp_pids, s.mcp_commands = set(), []
    s.calls = LoopOnly()
    assert not await s.has_background_work()
    s.calls["toolu_1"] = {"agent": True, "background": True}
    assert await s.has_background_work()
    s.thread = type("T", (), {"title": "t"})()
    svc = ToySvc(base)
    try:
        svc.sessions["t1"] = s
        q = await svc.quiet()
        assert not q["quiet"] and q["busy"][0]["thread_id"] == "t1"
        s.calls = LoopOnly()
        assert (await svc.quiet())["quiet"]
    finally:
        svc.sessions.pop("t1", None)
        await svc.shutdown()
