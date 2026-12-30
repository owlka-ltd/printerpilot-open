"""End-to-end harness for the shared chat engine (``claude_tab``) with a REAL ``claude`` CLI.

Proof is built first and runs on every engine change.
This is the skeleton (step 1). Later steps add their scenarios as more ``test_*`` files in this folder, using the same
two fixtures from ``conftest.py``: ``product`` (a tab service on the real CLI) and ``ask_store`` (a THROWAWAY Owlka-like
card store on its own port).

WHAT IS REAL: the engine (TabService / ClaudeSession / SessionMcp, unchanged), the ``claude`` binary, its stream-json session,
Owlka's sign-in folder (so it runs on the user's subscription, never an API key: ``llm.STRIP_ENV``), process groups and kills.

WHAT IS NOT, ON PURPOSE:
  * The safety gate, unless a scenario asks for it (``E2EService(real_gate=True)``, cards-to-Owlka, plan step 3): then the
    REAL ``printerpilot-gate`` binary runs after ``record_hook.py``, pointed at ``ask_store`` (``OWLKA_ASK_URL``) with a
    stand-in reviewer ``claude`` (``fake_reviewer/claude``, always "escalate") on its PATH, so no Opus is spent: a money
    step cards whatever the reviewer says. Otherwise the only hook is ``record_hook.py``, which allows every step.
  * The user's own settings. ``--setting-sources ""`` (engine default) loads no user or project settings, so none of the Mac's hooks
    (the Owlka gate hook that posts to 127.0.0.1:8097, the printer hook, Stop hooks) run inside the harness.
  * The ask store. ``OwlkaLikeAskStore`` is a stand-in with Owlka's route shapes (POST /ask, GET /ask/<id>,
    GET /asks/pending, token header) on a random port and its own sqlite in the test's tmp folder. It also stands in for
    Owlka's task intake (POST /task, GET /task/<id>, plan step 4): a hand-off is recorded there and opens no tab.

NEVER TOUCHED (``install_guards``, a process-wide audit hook): 127.0.0.1:8097, ``~/.claude/asks-rust.sqlite3``, and Apple's
push hosts. Like ``live_data_guard``, it sees THIS process only; the ``claude`` child is kept away by its settings above.

THREAT MODEL: accidents (a scenario pointed at the real cards or phone by mistake), not a hostile test.
"""
from __future__ import annotations

import asyncio
import json
import os
import signal
import sys
import time
from pathlib import Path
from typing import Any

from claude_tab import gate, llm, mcp, session as S, service as V, signin, tools as T
from claude_tab.thread import ThreadStore

HERE = Path(__file__).resolve().parent
LIVE_ASK_PORT = 8097
LIVE_ASK_DB = Path.home() / ".claude" / "asks-rust.sqlite3"
PUSH_HOSTS = ("api.push.apple.com", "api.sandbox.push.apple.com", "api.development.push.apple.com")
# The real Owlka sign-in folder, stated literally: the hub conftest points llm.OWLKA_CONFIG_DIR at a temp folder so unit
# tests never read it; the e2e run needs the real one to sign in.
OWLKA_SIGNIN = Path.home() / "Library" / "Application Support" / "com.owlka.desktop" / "claude-config"
MODEL = os.environ.get("PP_E2E_MODEL", "sonnet")
GATE_WATCHDOG_S = int(os.environ.get("PP_E2E_GATE_WATCHDOG_S", "60"))   # the hold gets this less the reference app's 15 s margin


def gate_binary() -> Path:
    """The current gate build (one with Owlka cards): $PRINTERPILOT_GATE_TEST_BIN, else hub/gate's own release build."""
    for p in (os.environ.get("PRINTERPILOT_GATE_TEST_BIN"), HERE.parents[1] / "gate/target/release/printerpilot-gate"):
        if p and Path(p).is_file():
            return Path(p)
    raise AssertionError("no printerpilot-gate build: set PRINTERPILOT_GATE_TEST_BIN or cargo build --release in hub/gate")         # cheap enough to run on every engine change
TURN_TIMEOUT_S = float(os.environ.get("PP_E2E_TURN_TIMEOUT", "300"))


# ---------------------------------------------------------------- guards
class HarnessGuardError(AssertionError):
    pass


_guard_installed = False


def _guard(event: str, args: tuple) -> None:
    if event == "socket.connect":
        addr = args[1] if len(args) > 1 else None
        if isinstance(addr, tuple) and len(addr) >= 2 and addr[1] == LIVE_ASK_PORT and str(addr[0]) in (
                "127.0.0.1", "::1", "localhost"):
            raise HarnessGuardError("the e2e harness must never reach Owlka's real card server on 127.0.0.1:8097")
    elif event == "socket.getaddrinfo":
        host = str(args[0] or "").lower() if args else ""
        if any(host == h or host.endswith("." + h) for h in PUSH_HOSTS):
            raise HarnessGuardError(f"the e2e harness must never push to a phone ({host})")
    elif event in ("sqlite3.connect", "open"):
        p = args[0] if args else None
        if isinstance(p, (str, bytes, os.PathLike)):
            try:
                real = os.path.realpath(os.fsdecode(p).split("?")[0].removeprefix("file:"))
            except (TypeError, ValueError):
                return
            if real.startswith(os.path.realpath(LIVE_ASK_DB)):
                raise HarnessGuardError("the e2e harness must never open the user's real card store asks-rust.sqlite3")


def install_guards() -> None:
    """Idempotent; an audit hook cannot be removed, which is the point."""
    global _guard_installed
    if not _guard_installed:
        sys.addaudithook(_guard)
        _guard_installed = True


# ---------------------------------------------------------------- the throwaway Owlka-like card store
sys.path.insert(0, str(HERE.parent))                     # tests/: the shared throwaway card server
from owlka_fake import FakeOwlka  # noqa: E402


class OwlkaLikeAskStore(FakeOwlka):
    """The throwaway Owlka-like card server (``tests/owlka_fake.py``: Owlka's route shapes, the token header, one-shot
    claims, DEDUP-1 folding) on a random port with its own sqlite in the test's tmp folder. Plus ``POST
    /ask/<id>/answer``, the harness standing in for the user's tap."""

    def rows(self, state: str) -> list[dict]:
        return [e for e in (self.envelope(i) for i in self.ids(state)) if e]


# ---------------------------------------------------------------- the product: a tab service on the real CLI
class E2ESession(S.ClaudeSession):
    PRODUCT = "the e2e harness"

    class MCP_CLASS(mcp.SessionMcp):
        server_name, product, person = "e2e", "the e2e harness", "the tester"

    def gate_folder(self, thread_id: str) -> Path:
        return gate.thread_dir(self.service.base / "gate", thread_id)

    def gate_ready(self, claude: str | None) -> Any:
        return gate.Ready(True, str(HERE / "record_hook.py"))

    def write_settings_for(self, d: Path, ready: Any, claude: str | None) -> Path:
        cmd = f"{sys.executable} {ready.binary} {self.service.tool_log}"
        hooks = [{"type": "command", "command": cmd, "timeout": 30}]
        svc = self.service
        if svc.real_gate:
            import shlex
            env = {"PATH": f"{svc.fake_reviewer_dir}:/usr/bin:/bin", "OWLKA_EXTRA_BIN_DIRS": str(svc.fake_reviewer_dir),
                   "OWLKA_ASK_URL": svc.ask_store.url, "OWLKA_ASK_TOKEN": svc.ask_store.token,
                   "PRINTERPILOT_GATE_WATCHDOG_S": str(GATE_WATCHDOG_S), "HOME": str(svc.base / "gate-home")}
            prefix = "env " + " ".join(f"{k}={shlex.quote(v)}" for k, v in env.items())
            hooks.append({"type": "command", "timeout": gate.HOOK_TIMEOUT_S, "command":
                          f"{prefix} {shlex.quote(str(gate_binary()))} hook --turn {shlex.quote(str(self.gdir))} "
                          f"--product 'the e2e harness' --own-mcp e2e || {{ echo 'gate gave no answer' >&2; exit 2; }}"})
        p = d / "settings.json"
        p.write_text(json.dumps({"hooks": {"PreToolUse": [{"matcher": "*", "hooks": hooks}]}}))
        return p

    def work_dir(self) -> Path:
        return self.service.base / "home"

    def make_mcp(self) -> Any:
        m = super().make_mcp()
        if self.service.hand_off:
            m.hand_off_cwd = str(self.service.base / "repo")     # hand_to_owlka offered (plan step 4)
        return m

    def session_folder(self) -> Path:
        return self.service.base / "sessions" / self.thread.id


class E2EService(V.TabService):
    product = "the e2e harness"
    context_tag = "e2e_context"
    session_class = E2ESession

    def __init__(self, base: Path, ask_store: OwlkaLikeAskStore, real_gate: bool = False, hand_off: bool = False) -> None:
        self.base = Path(base)
        self.hand_off = hand_off
        self.ask_store = ask_store
        self.tool_log = self.base / "tool_calls.jsonl"
        self.real_gate = real_gate
        self.fake_reviewer_dir = self.base / "fake_reviewer"
        if real_gate:
            self.fake_reviewer_dir.mkdir(parents=True, exist_ok=True)
            c = self.fake_reviewer_dir / "claude"
            c.write_text("#!/bin/sh\necho '{\"decision\": \"escalate\", \"reasoning\": \"e2e stand-in reviewer\"}'\n")
            c.chmod(0o755)
            (self.base / "gate-home" / ".claude").mkdir(parents=True, exist_ok=True)
        super().__init__(lambda: type("Ctx", (), {})(), ThreadStore(self.base / "threads"))
        self.owlka_every_s = 2.0

    def gate_base(self) -> Path:
        return self.base / "gate"

    def owlka(self) -> Any:
        from claude_tab import owlka_cards
        return owlka_cards.Owlka(url=self.ask_store.url, token=self.ask_store.token)

    def registry(self, **kw: Any) -> Any:
        return T.Registry([])


def provider() -> llm.SessionProvider:
    """The user's subscription through Owlka's sign-in folder, exactly as another app's tabs run (no API key,
    ever)."""
    account, token = signin.DEFAULT_ID, None
    for aid in signin.order():                           # Owlka's active account first, capped ones skipped
        if aid == signin.DEFAULT_ID:
            break
        token = signin.read_token(aid)
        if token:
            account = aid
            break

    def extra() -> dict:
        out = signin.session_env_extra(OWLKA_SIGNIN if OWLKA_SIGNIN.is_dir() else None, token, account)
        # Started from inside a Claude Code session: do not let the child think it is that session's helper.
        for k in ("CLAUDE_CODE_MESSAGING_SOCKET", "CLAUDE_CODE_MESSAGING_TOKEN", "CLAUDE_CODE_CHILD_SESSION",
                  "CLAUDE_CODE_SESSION_ID", "CLAUDE_CODE_SSE_PORT"):
            out[k] = None
        return out
    return llm.SessionProvider(model=MODEL, env_extra=extra)


# ---------------------------------------------------------------- helpers for scenarios
async def wait_job(svc: V.TabService, job: V.ChatJob, timeout: float = TURN_TIMEOUT_S) -> V.ChatJob:
    """Follows a job to its end, including a follow-on job the session started for a message still unanswered."""
    end = time.time() + timeout
    while time.time() < end:
        if job.state not in (V.RUNNING, V.QUEUED):
            t = svc.threads.get(job.thread_id)
            nxt = svc.jobs.get(getattr(t, "job_id", None) or "") if t is not None else None
            if nxt is not None and nxt is not job and nxt.state in (V.RUNNING, V.QUEUED):
                job = nxt
                continue
            return job
        await asyncio.sleep(0.25)
    raise AssertionError(f"job {job.id} still {job.state} after {timeout:.0f}s: {job.note}")


async def wait_tool(svc: E2EService, tool: str, timeout: float = 120) -> dict:
    end = time.time() + timeout
    while time.time() < end:
        for line in (svc.tool_log.read_text().splitlines() if svc.tool_log.exists() else []):
            row = json.loads(line)
            if row.get("tool_name") == tool:
                return row
        await asyncio.sleep(0.25)
    raise AssertionError(f"the model never started {tool} within {timeout:.0f}s")


def kill_session_process(svc: V.TabService, thread_id: str) -> int:
    """SIGKILL the tab's ``claude`` and its whole process group (it runs in its own session), as a crash would."""
    s = svc.sessions[thread_id]
    pid = s.proc.pid
    os.killpg(pid, signal.SIGKILL)
    return pid


async def wait_reply(svc: V.TabService, thread_id: str, word: str, timeout: float = TURN_TIMEOUT_S) -> str:
    """What the person sees: an assistant message in the conversation containing ``word``, whichever job or
    self-started turn (a background task finishing) wrote it. Returns that message."""
    from claude_tab.thread import ROLE_ASSISTANT
    end = time.time() + timeout
    while time.time() < end:
        t = svc.thread(thread_id)
        for turn in (t.turns if t is not None else []):
            if turn.role == ROLE_ASSISTANT and word.upper() in (turn.text or "").upper():
                return turn.text
        await asyncio.sleep(0.5)
    t = svc.thread(thread_id)
    said = [x.text[:120] for x in t.turns if x.role == ROLE_ASSISTANT] if t is not None else []
    raise AssertionError(f"no reply containing {word!r} within {timeout:.0f}s; the assistant said: {said}")


def customer_messages(svc: V.TabService, thread_id: str) -> list[str]:
    from claude_tab.thread import ROLE_CUSTOMER
    return [t.text for t in svc.threads.get(thread_id).turns if t.role == ROLE_CUSTOMER]
