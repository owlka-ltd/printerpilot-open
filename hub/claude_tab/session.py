"""A chat TAB is a long-lived Claude Code session, exactly as a reference app tab is. Shared by every product.

WHAT A REFERENCE APP TAB IS, AND SO WHAT THIS IS (the desktop app ``rpc_engine/agent``):
  * ONE ``claude -p --input-format stream-json --output-format stream-json`` per tab, alive across messages.
  * A follow-up is written straight into that process's stdin, busy or not. Claude Code folds a message written mid-turn
    into the running turn at its next tool boundary; ``--replay-user-messages`` echoes each message as it is taken in,
    which is how a job knows when every message has been answered.
  * ``--session-id`` the first time, ``--resume`` after, so memory survives the process.
  * No ``--restricted``, no ``--tools`` list, no sandbox, no turn or session time limit. The home folder is where it
    starts, not a fence.
  * Safety is the PreToolUse hook on every tool: the product's build of Owlka's own judge, plus the hooks the product adds.
  * Stop is the reference app's interrupt control request.

WHAT THE PRODUCT ADDS BECAUSE IT, NOT A WINDOW, OWNS THE PROCESS
  * Every message is saved to the thread BEFORE it is written to stdin, and messages written but not yet echoed are kept
    and written again if the process dies and is resumed. A message is never lost.
  * A job never stays ``running`` with nothing behind it: it ends when the process exits, when an interrupt is answered, or
    when the session has said nothing for ``STALL_S`` with no tool, hook or card in flight.
  * After a restart the service resumes a tab that was mid-task and tells it to check what it already did.
  * An idle process exits after ``IDLE_CLOSE_S`` and is ``--resume``d on the next message. Never while it still has
    background children.
  * When the allowance runs out: the product's next ACCOUNT first (``next_account``), then the next model down Owlka's
    ladder, same session, the unanswered message again.

THE SEAMS (override in a subclass; PrinterPilot's is ``printerpilot_hub.chat.session.ClaudeSession``):
  ``gate_folder``, ``gate_ready``, ``write_settings_for``, ``work_dir``, ``session_folder``, ``system_prompt``,
  ``allowed_tools``, ``make_mcp``, ``claude_binary``, ``open_process``, ``new_observer``, ``finish_extras``,
  ``lost_session_message``, the accounts (``accounts_in_play``, ``account_file``, ``account_token_reader``; the switch
  itself is ``next_account`` here, on ``signin.next_account``), and the error type ``START_ERRORS``.

THREAT MODEL: accidents (the review bar).
"""
from __future__ import annotations

import asyncio
import json
import logging
import sys
import time
import uuid
from pathlib import Path
from typing import Any

from . import gate, llm, osops, signin
from .mcp import SessionMcp
from .thread import ROLE_ASSISTANT, ROLE_CUSTOMER, ROLE_TOOL, clip_turn

log = logging.getLogger("claude_tab.session")

IDLE_CLOSE_S = 30 * 60
MAX_LIVE = 8                       # soft: the oldest idle tab is closed first; a busy one never is
STALL_S = 20 * 60                  # silent this long with nothing in flight = the session is wedged
RESUME_WINDOW_S = 2 * 3600         # a tab mid-task when the product stopped is resumed if it was this recent
MAX_RESUMED = MAX_LIVE
WATCH_EVERY_S = 30.0

# MEASURED (tests/e2e/test_e2e_finish.py): Skill, Monitor and ListAgents RAN in an app tab without being on this list, so
# ``--allowedTools`` pre-approves and does not restrict; these are listed so the reach is stated, not to unlock it.
APP_TOOLS_ADDED = ("Skill", "Monitor", "ListMcpResourcesTool", "ReadMcpResourceTool", "ReadMcpResourceDirTool")
# NOT pre-approved: SendMessage and ListAgents. Both run unlisted (measured), and they reach the user's OTHER Claude sessions on this Mac, not only this tab's own sub-agents. ListAgents is a read and runs.
# SendMessage, where the chat has hand_to_owlka, is answered by the gate as Owlka work (``gate/src/system_work.rs``), never a card. DELIBERATELY NOT here (§9): EnterWorktree / ExitWorktree (git work:
# ``hand_to_owlka``); CronCreate / CronDelete / CronList / ScheduleWakeup (they live only as long as the session process, which an app closes when idle, so a "later" would be lost silently; another app's
# reminders and alarms do that job durably); PushNotification (the app pushes its own reply notice, ``reply_alert``); AskUserQuestion / ExitPlanMode (absent from a headless session; ``ask_the_customer`` asks).
APP_TOOLS_LEFT_OUT = ("EnterWorktree", "ExitWorktree", "CronCreate", "CronDelete", "CronList", "ScheduleWakeup",
                      "PushNotification", "AskUserQuestion", "ExitPlanMode")

# Every built-in tool, pre-approved, because the gate only ever DENIES and in `default` mode a tool that is not
# pre-approved is refused by Claude Code itself with nobody to ask. Owlka's tabs get the same reach.
BUILTIN_TOOLS = ("Bash", "PowerShell", "Read", "Write", "Edit", "MultiEdit", "NotebookEdit", "NotebookRead", "Glob",
                 "Grep", "LS", "WebSearch", "WebFetch", "TodoWrite", "Task", "Agent", "TaskCreate", "TaskUpdate",
                 "TaskStop", "TaskOutput", "BashOutput", "KillShell", "ToolSearch", "ListMcpResources",
                 "ReadMcpResource",
                 # THE TOOL GAP LIST (Claude Code 2.1.317): skills (the bundled ones:
                 # --setting-sources "" loads no user skill), watching a command, and the MCP resource tools under their
                 # real names. Every one is still judged by the gate like any other step.
                 *APP_TOOLS_ADDED)

# The reference app's standing conventions, appended to every gated session's prompt (the desktop app
# `gate_provision.rs`), copied verbatim and pinned against that source by PrinterPilot's
# `test_chat_session_matches_owlka.py`.
RATIONALE_NUDGE = ("Before any irreversible or destructive action (deleting or overwriting files, force-pushing, "
                   "resetting or rewinding history, disabling a safety check, or publishing or releasing), first state "
                   "in ONE plain sentence WHY you are doing it and what you expect to happen — the owner of this Mac may "
                   "see only that sentence when they approve it on their phone, so make it stand on its own without "
                   "jargon.")
TODO_NUDGE = ("For any multi-step or non-trivial piece of work, use the TodoWrite tool to record a short checklist of the "
              "steps before you start, and update each item's status (pending, in_progress, completed) as you go — keep "
              "exactly one item in_progress at a time. The owner reads this checklist as your progress, not merely that "
              "you are busy, so use it even though it is not otherwise brought to your attention.")

STOPPED_TEXT = "Stopped, as you asked."

# CLAUDE DIED MID-TURN, THE PRODUCT DID NOT: its session is resumed and told to carry on, rather
# than the job failing and waiting for the person to write again. At most MAX_REVIVES per job, so a session that dies
# every time it starts ends the job with the old plain failure instead of looping.
MAX_REVIVES = 2
REVIVE_NOTE = ("Your process stopped unexpectedly in the middle of this (it was ended from outside; nothing you did). "
               "Carry on from where you were. Check what you already did (files written, commands run, steps taken) "
               "before repeating anything, and do not repeat a step that changes something until you have checked it "
               "did not already happen. Then finish answering what I asked.")

# THE REFERENCE APP'S STATUS BLOCK (the desktop app `rpc_engine/agent/event.rs`, `SessionFacts::running_tool_calls` /
# `background_agents`): the spawn tools whose `tool_result` is NOT their end when they were launched into the background.
# Their end is Claude Code's own `{"type":"system","subtype":"task_notification","tool_use_id":...}`. Every other call ends
# at its result.
SUBAGENT_TOOL_NAMES = ("Task", "Agent")
ASYNC_LAUNCH_MARK = "Async agent launched"


def is_async_launch_result(text: str) -> bool:
    return ASYNC_LAUNCH_MARK in text


class TabError(Exception):
    """The tab could not start. ``reason`` and ``fix`` are plain words for the person."""

    def __init__(self, reason: str, fix: str = "") -> None:
        super().__init__(reason)
        self.reason, self.fix = reason, fix


def restarted_note(product: str) -> str:
    return (f"{product} restarted while you were working on this. Carry on from where you were. Check what you "
            "already did (files written, steps taken) before repeating anything, and do not repeat a step that "
            "changes something until you have checked it did not already happen.")


def thread_times(thread: Any) -> dict[str, Any]:
    """When Claude last replied and when the person last wrote, for "Replied 4m ago" / "Sent 4m ago". None if never."""
    reply = sent = None
    for t in reversed(getattr(thread, "turns", None) or []):
        if reply is None and t.role == ROLE_ASSISTANT:
            reply = round(t.at, 1)
        elif sent is None and t.role == ROLE_CUSTOMER:
            sent = round(t.at, 1)
        if reply is not None and sent is not None:
            break
    return {"last_reply_at": reply, "last_sent_at": sent}


def describe(name: str, inp: Any) -> str:
    """One plain line for a step, for the "Used tools" row."""
    i = inp if isinstance(inp, dict) else {}
    for k in ("description", "command", "url", "query", "file_path", "notebook_path", "pattern", "prompt"):
        v = i.get(k)
        if isinstance(v, str) and v.strip():
            return f"{name}: {v.strip().splitlines()[0][:200]}"
    if name == "TodoWrite" and isinstance(i.get("todos"), list):
        todos = [t for t in i["todos"] if isinstance(t, dict)]
        done = sum(1 for t in todos if t.get("status") == "completed")
        now = next((str(t.get("content") or "") for t in todos if t.get("status") == "in_progress"), "")
        return f"Checklist: {done} of {len(todos)} done" + (f"; now: {now[:120]}" if now else "")
    return name


def result_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return " ".join(str(c.get("text") or "") for c in content if isinstance(c, dict))
    return ""


def was_refused(text: str) -> bool:
    """A step a hook or a permission rule refused. Claude Code's own "Blocked: sleep ..." advice is not a refusal."""
    low = text.lower()
    if "<tool_use_error>" in low and "hook" not in low:
        return False
    return any(w in low for w in ("hook", "safety check", "denied", "permission", "refused"))


def signin_hooks(config_dir: str | None, skip: str = "owlka-gate1-hook") -> list[dict[str, Any]]:
    """Every PreToolUse hook the sign-in folder's own settings carry, except Owlka's own gate (replaced by the product's build
    of the same judge, which posts its cards to Owlka). On the user's Mini the sign-in folder IS Owlka's, so a tab runs
    exactly the hooks an Owlka tab runs there (printer safety, merge, review level, ...). Re-read at every spawn. Unreadable
    or absent: none, and the gate still applies."""
    base = signin.folder(config_dir)
    try:
        s = json.loads((base / "settings.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    out: list[dict[str, Any]] = []
    for entry in ((s.get("hooks") or {}).get("PreToolUse") or []) if isinstance(s, dict) else []:
        if not isinstance(entry, dict):
            continue
        hooks = [h for h in (entry.get("hooks") or []) if isinstance(h, dict) and skip not in json.dumps(h)]
        if hooks:
            out.append({**entry, "hooks": hooks})
    return out


def _signin_folder(config_dir: str | None) -> Path:
    return signin.folder(config_dir)


def mcp_command_lines(cfg: Any) -> list[tuple[str, str]]:
    """Each stdio server in an MCP config as (``command``, its ``args`` joined), the way ``ps`` shows a command line."""
    servers = cfg.get("mcpServers") if isinstance(cfg, dict) else None
    out: list[tuple[str, str]] = []
    for v in (servers or {}).values() if isinstance(servers, dict) else ():
        if isinstance(v, dict) and isinstance(v.get("command"), str) and v["command"].strip():
            args = v.get("args") if isinstance(v.get("args"), list) else []
            out.append((v["command"].strip(), " ".join(str(a) for a in args if isinstance(a, (str, int, float)))))
    return out


def _program(path: str) -> str:
    """A program's name for comparison: its file name, lower case, without a version (`python3.14`, `Python`: python)."""
    return path.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1].lower().rstrip("0123456789.")


def runs_mcp_command(command_line: str, servers: list[tuple[str, str]]) -> bool:
    """Is ``command_line`` one of these servers? Its whole command line, or (when it has arguments) a line ENDING in
    them whose program has the same name: the system can rewrite the program's PATH (a Mac's Python re-runs itself as
    .../Python.app/Contents/MacOS/Python), never its arguments. A background shell's line is a shell running Claude
    Code's own bookkeeping, so neither its program nor its ending matches a server's."""
    line = command_line.strip()
    for cmd, args in servers:
        whole = f"{cmd} {args}".strip()
        if line == whole:
            return True
        if args and line.endswith(" " + args) and _program(line[: -len(args) - 1]) == _program(cmd):
            return True
    return False


def signin_mcp_servers(config_dir: str | None, skip: tuple[str, ...] = ()) -> dict[str, dict[str, Any]]:
    """The sign-in folder's MCP servers (Owlka's connectors). A tab runs under ``--strict-mcp-config`` (so the product's
    own server is never shadowed by a stray project ``.mcp.json``), which is why they are handed over explicitly, re-read
    at every spawn. ONE copy: ``signin.mcp_servers``."""
    return signin.mcp_servers(config_dir, skip)


def signin_env(config_dir: str | None) -> dict[str, str]:
    """The ``env`` block of the sign-in folder's settings.json, for the tab's ``--settings`` (a tab starts with
    ``--setting-sources ""``). ONE copy: ``signin.settings_env``."""
    return signin.settings_env(config_dir)


class ClaudeSession:
    """One chat tab's live Claude Code session. Owned by ``TabService.sessions``; at most one per thread."""

    PRODUCT = "the app"
    MCP_CLASS = SessionMcp
    START_ERRORS: tuple[type[BaseException], ...] = (TabError, OSError, ConnectionError)
    NO_START = ("Claude could not be started on this Mac.", "Check that Claude Code runs in a terminal, then try again.")
    NO_GATE = "The safety check is not available on this Mac right now."

    def __init__(self, service: Any, thread: Any, provider: Any, ctx: Any, reg: Any, base_system: str) -> None:
        self.service, self.thread, self.provider, self.ctx, self.reg = service, thread, provider, ctx, reg
        self.base_system = base_system
        self.model: str = getattr(provider, "model", "") or "opus"
        self.proc: Any = None
        self.mcp: Any = None
        self.gdir = self.gate_folder(thread.id)
        self._tmp: Path | None = None
        self._reader: asyncio.Task | None = None
        self._stderr: asyncio.Task | None = None
        self._lock = asyncio.Lock()
        self.order = asyncio.Lock()               # messages reach the session in the order they were saved
        self.saw_init = False
        # The session's own stdio MCP servers, which are its children for as long as it lives and are NOT background
        # work (`has_children`): the children it had when it first said `init`, as (pid, command line), and the
        # configured command lines.
        self.mcp_commands: list[tuple[str, str]] = []
        self.mcp_pids: set[tuple[int, str]] = set()
        self.job: Any = None
        self.obs: Any = None
        self.unconsumed: list[str] = []           # written, not yet echoed back
        self.texts: list[str] = []                # assistant prose since the last tool step
        self.in_flight: dict[str, dict[str, Any]] = {}
        # Every MAIN-session tool call still running, for the status block (`activity()`): unlike `in_flight` it outlives
        # the job, because a sub-agent launched into the background keeps working after the reply ("1 task running (1
        # agent)" matters most then). Cleared only when the process exits, which ends every one of them.
        self.calls: dict[str, dict[str, Any]] = {}
        self.live_model: str = ""                 # what Claude Code says the main session runs (init, then each reply)
        self.hook_running = 0
        self.last_output = time.time()
        self.last_active = time.time()
        self.started_at = 0.0
        self.stopping = False
        self.closing = False
        self.quiet_exit = False                   # a model change or shutdown: whoever closed it carries on
        self.ending = False                       # closed ON PURPOSE to end its job (the stall watch): never revived
        self.revives = 0                          # times this job's process died and was resumed (MAX_REVIVES)
        self.err_tail: list[str] = []
        self.done: asyncio.Future | None = None

    # ---- seams -------------------------------------------------------------------------------------------------
    def gate_folder(self, thread_id: str) -> Path:
        raise NotImplementedError

    def claude_binary(self) -> str | None:
        return llm.find_claude()

    def gate_ready(self, claude: str | None) -> Any:
        """-> an object with ``ok`` and ``binary``. No gate, no tab."""
        raise NotImplementedError

    def write_settings_for(self, d: Path, ready: Any, claude: str | None) -> Path:
        """Write the tab's ``--settings`` (the PreToolUse hooks) into ``d``; return its path."""
        raise NotImplementedError

    def work_dir(self) -> Path:
        return Path.home()

    def session_folder(self) -> Path:
        raise NotImplementedError

    def system_prompt(self) -> str:
        return self.base_system + "\n\n" + RATIONALE_NUDGE + "\n\n" + TODO_NUDGE

    def full_system_prompt(self) -> str:
        """The product's prompt, then the engine's word on system work (``TurnMcp.system_work_note``): ONE wording for
        every product, saying hand_to_owlka where this tab has it and "not done here" where it does not."""
        out = self.system_prompt()
        for name in ("system_work_note", "show_file_note"):          # show_file_note: TurnMcp, where this tab can
            note = getattr(self.mcp, name, None)
            extra = note() if callable(note) else ""
            if extra:
                out += f"\n\n{extra}"
        return out

    def allowed_tools(self) -> str:
        return ",".join((*BUILTIN_TOOLS, f"mcp__{self.MCP_CLASS.server_name}"))

    def extra_args(self) -> tuple[str, ...]:
        """More flags for the session (e.g. Another app's own MCP servers already go in mcp.json)."""
        return ()

    def mcp_config(self) -> dict[str, Any]:
        return self.mcp.config()

    def make_mcp(self) -> Any:
        owlka = getattr(self.service, "owlka", None)
        return self.MCP_CLASS(self.reg, self.ctx, self.thread, self.job, self.service.threads.save, gate_dir=self.gdir,
                              owlka=owlka() if callable(owlka) else None)

    async def open_process(self, extra: tuple[str, ...], cwd: str) -> Any:
        return await self.provider.open_session(model=self.model, extra=extra, cwd=cwd)

    def new_observer(self) -> Any:
        return _NoObserver()

    def finish_extras(self) -> None:
        """At the end of a job, before the answer: a product's own extras."""

    def lost_session_message(self, text: str) -> str:
        return ("(Your earlier session could not be found, so the conversation so far is attached below.) " + text
                + "\n\n<conversation_so_far>\n" + json.dumps(self.thread.transcript(), default=str)
                + "\n</conversation_so_far>")

    def is_exhausted(self, raw: str) -> bool:
        return llm.is_exhausted(raw) or self.account_lapsed(raw)

    def fallback(self, model: str) -> tuple[str, ...]:
        return llm.fallback_models(model)

    # ---- Owlka's ACCOUNTS: one implementation for every product. A product whose tabs run as
    # Owlka's accounts says so (``accounts_in_play``) and, if it reads them from elsewhere, where (``account_file``,
    # ``account_token_reader``); it applies ``self.account`` to its own spawn environment. The switch itself is
    # ``signin.next_account``, which shares the cap with the other app and the safety check through the caps file.
    account: str | None = None

    def accounts_in_play(self) -> bool:
        return False

    def account_file(self) -> str | None:
        """Owlka's accounts file (None: ``signin.STATE_PATH``)."""
        return None

    def account_token_reader(self) -> Any:
        """How an account's token is read (None: the Keychain, ``signin.read_token``)."""
        return None

    def first_account(self) -> str | None:
        """The account a tab with none yet starts on: Owlka's active one unless capped (``signin.order``); None if every
        one is capped (the product decides what that means for its spawn)."""
        from . import signin
        order = signin.order(self.account_file())
        return order[0] if order else None

    def account_lapsed(self, raw: str) -> bool:
        """A capped account or a LAPSED LOGIN ("Not logged in") moves the tab to the next account, but only while there IS
        another one: a plain signed-out Mac must not step down the model ladder for an error a smaller model cannot fix."""
        if not self.accounts_in_play():
            return False
        from . import signin
        return signin.is_usage_limit(raw) and signin.next_account(
            self.account, path=self.account_file(), token_reader=self.account_token_reader(), mark=False) is not None

    async def next_account(self) -> bool:
        """The allowance ran out: mark this account capped for everyone and switch to the next. True if it switched."""
        if not self.accounts_in_play():
            return False
        from . import signin
        nxt = signin.next_account(self.account, path=self.account_file(), token_reader=self.account_token_reader())
        if nxt is None:
            return False
        self.account = nxt
        return True

    # ---- state -------------------------------------------------------------------------------------------------
    @property
    def alive(self) -> bool:
        return self.proc is not None and self.proc.returncode is None

    @property
    def busy(self) -> bool:
        return self.job is not None

    def session_id(self) -> str:
        if not self.thread.session_id:
            self.thread.session_id = str(uuid.uuid4())
        return self.thread.session_id

    # ---- starting ----------------------------------------------------------------------------------------------
    async def _spawn(self, resume: bool) -> None:
        claude = self.claude_binary()
        # Off the event loop: the self-test is a subprocess, and a slow or retried one must never freeze every other tab
        # (and the product's routes that wait on the loop) while it runs.
        ready = await asyncio.to_thread(self.gate_ready, claude)
        if not ready.ok:
            raise TabError(self.NO_GATE, "Ask again in a minute.")
        gate.allow_asking(self.gdir)
        if self.mcp is None:
            self.mcp = self.make_mcp()
            self.mcp.session = self
            await self.mcp.start()
        hands_off = getattr(self.mcp, "hands_off", None)
        gate.allow_hand_off(self.gdir, bool(hands_off()) if callable(hands_off) else False)
        if self._tmp is None:
            self._tmp = self.session_folder()
            self._tmp.mkdir(parents=True, exist_ok=True)
        settings = await asyncio.to_thread(self.write_settings_for, self._tmp, ready, claude)
        cfg = self._tmp / "mcp.json"
        mcp_cfg = self.mcp_config()
        cfg.write_text(json.dumps(mcp_cfg), encoding="utf-8")
        self.mcp_commands = mcp_command_lines(mcp_cfg)
        self.mcp_pids = set()
        try:
            osops.make_private(cfg)
        except OSError:
            pass
        cwd = self.work_dir()
        try:
            cwd.mkdir(parents=True, exist_ok=True)
        except OSError:
            cwd = Path.home()
        # NO SECOND PROCESS ON ONE SESSION: a `claude` this product left running for this tab (it stopped without
        # shutting its tabs down) is ended first, by its recorded pid, before this one resumes the same session id.
        reap = getattr(self.service, "reap_leftovers", None)
        if callable(reap):
            try:
                await asyncio.to_thread(reap, self.thread.id)
            except Exception:                      # noqa: BLE001 - a failed sweep must not stop the tab starting
                log.exception("ending a leftover chat session failed")
        extra = ("--resume" if resume else "--session-id", self.session_id(),
                 "--setting-sources", "", "--strict-mcp-config", "--mcp-config", str(cfg),
                 "--allowedTools", self.allowed_tools(), "--append-system-prompt", self.full_system_prompt(),
                 "--settings", str(settings), *self.extra_args())
        self.saw_init = False
        self.ending = False
        self.proc = await self.open_process(extra, str(cwd))
        record = getattr(self.service, "record_process", None)
        if callable(record) and isinstance(getattr(self.proc, "pid", None), int):
            record(self.thread.id, self.proc.pid, self.session_id())
        self.started_at = self.last_output = time.time()
        self.err_tail = []
        self._reader = asyncio.ensure_future(self._read(self.proc))
        self._stderr = asyncio.ensure_future(self._drain_err(self.proc))
        self.thread.session_live = True

    async def ensure(self) -> None:
        if not self.alive:
            await self.service._make_room(self)
            await self._spawn(resume=bool(self.thread.session_started))

    # ---- writing -----------------------------------------------------------------------------------------------
    async def _write(self, text: str) -> None:
        line = json.dumps({"type": "user", "message": {"role": "user", "content": text}}) + "\n"
        self.proc.stdin.write(line.encode("utf-8"))
        await self.proc.stdin.drain()

    async def send(self, job: Any, text: str) -> None:
        """Feed one message (already saved in the thread by the caller). Starts or resumes the process as needed."""
        async with self._lock:
            self.last_active = time.time()
            if self.job is None:
                self._begin(job)
            self.unconsumed.append(text)
            try:
                await self.ensure()
                await self._write(text)
            except self.START_ERRORS as e:
                self.unconsumed.remove(text)
                self._end_failed(getattr(e, "reason", None) or self.NO_START[0], getattr(e, "fix", "") or self.NO_START[1])
                return
            self.thread.session_started = True
            self.service.threads.save(self.thread)

    def _bind(self, thread: Any) -> None:
        """The ONE live Thread for this conversation, everywhere the session writes."""
        self.thread = thread
        if self.mcp is not None:
            self.mcp.thread = thread

    def _begin(self, job: Any) -> None:
        self._bind(self.thread)
        self.job = job
        # The stall clock starts when the session is given work, not at its last word. A tab's process can outlive its
        # turns (background work keeps it open; until then its own MCP servers did too, so it was never closed): left
        # at the last reply, hours old, the watch ended the very next message seconds after it was written, as "it
        # said nothing for 20 minutes" (a long-idle tab).
        self.last_output = time.time()
        job.activity = self.activity
        self.obs = self.new_observer()
        self.ctx.observe = self.obs.add
        self.texts = []
        self.stopping = False
        self.revives = 0
        self.done = asyncio.get_event_loop().create_future()
        if self.mcp is not None:
            self.mcp.begin(job)
        self.thread.job_id = job.id

    async def interrupt(self) -> bool:
        if self.job is None or not self.alive:
            return False
        self.stopping = True
        line = json.dumps({"type": "control_request", "request_id": f"tab-interrupt-{uuid.uuid4().hex[:8]}",
                           "request": {"subtype": "interrupt"}}) + "\n"
        try:
            self.proc.stdin.write(line.encode("utf-8"))
            await self.proc.stdin.drain()
        except (OSError, ConnectionError):
            await self.close(kill=True, ends_job=True)
        return True

    async def close(self, *, kill: bool = False, ends_job: bool = False) -> None:
        """End the process. Graceful (stdin closed, Claude Code saves and exits) unless `kill`, then its whole group."""
        self.closing = not ends_job
        self.ending = self.ending or ends_job
        p = self.proc
        if p is not None and p.returncode is None:
            try:
                if kill:
                    _kill(p)
                else:
                    p.stdin.close()
                await asyncio.wait_for(p.wait(), 20)
            except (asyncio.TimeoutError, OSError, ProcessLookupError):
                _kill(p)
        self._forget(p)
        if self._reader is not None and self._reader is not asyncio.current_task():
            try:
                await asyncio.wait_for(asyncio.shield(self._reader), 5)
            except (asyncio.TimeoutError, Exception):   # noqa: BLE001 - the reader ends with the process
                pass
        self.closing = False

    async def shutdown(self) -> None:
        self.quiet_exit = True
        await self.close(kill=True)
        if self.mcp is not None:
            await self.mcp.stop()
            self.mcp = None

    # ---- reading -----------------------------------------------------------------------------------------------
    async def _drain_err(self, proc: Any) -> None:
        try:
            while True:
                line = await proc.stderr.readline()
                if not line:
                    return
                self.err_tail = (self.err_tail + [line.decode("utf-8", "replace").rstrip()])[-20:]
        except Exception:                          # noqa: BLE001 - stderr is diagnostics only
            return

    async def _read(self, proc: Any) -> None:
        try:
            while True:
                raw = await proc.stdout.readline()
                if not raw:
                    break
                self.last_output = time.time()
                try:
                    ev = json.loads(raw)
                except ValueError:
                    continue
                if isinstance(ev, dict):
                    try:
                        await self._on_event(ev)
                    except Exception:              # noqa: BLE001 - one bad event must not orphan the job
                        log.exception("chat session event failed")
        except Exception:                          # noqa: BLE001
            log.exception("chat session reader failed")
        try:
            await proc.wait()
        except Exception:                          # noqa: BLE001
            pass
        self._forget(proc)
        if proc is self.proc:
            await self._on_exit(proc)

    async def _on_event(self, ev: dict[str, Any]) -> None:
        t, sub = ev.get("type"), ev.get("subtype")
        if t == "system":
            if sub == "init":
                if not self.saw_init and self.proc is not None:
                    # Its FIRST init, before any tool has run: every child it has now is one of its MCP servers
                    # (measured: all of them are up and connected by then). A later turn's init could already have a
                    # background shell, so only the first is taken.
                    kids = await asyncio.to_thread(osops.children, self.proc.pid)
                    self.mcp_pids = set(kids or [])
                self.saw_init = True
                if isinstance(ev.get("model"), str) and ev["model"].strip():
                    self.live_model = ev["model"].strip()
            elif sub == "task_notification":
                # Recorded whatever its status (completed / failed / killed): the call it names is no longer running.
                # Only a sub-agent ends here; an ordinary call ends at its own result.
                c = self.calls.get(str(ev.get("tool_use_id") or ""))
                if c is not None and c.get("agent"):
                    self.calls.pop(str(ev.get("tool_use_id")), None)
            elif sub in ("hook_started", "hook_response"):
                self.hook_running += 1 if sub == "hook_started" else -1
                self.hook_running = max(0, self.hook_running)
            return
        if t == "stream_event":
            e = ev.get("event") or {}
            d = e.get("delta") or {}
            if self.job is not None and ev.get("parent_tool_use_id") is None and d.get("type") == "text_delta":
                self.job.live_text = (getattr(self.job, "live_text", "") + str(d.get("text") or ""))[-4000:]
            return
        if t == "user":
            if ev.get("isReplay"):
                c = (ev.get("message") or {}).get("content")
                text = c if isinstance(c, str) else result_text(c)
                if text in self.unconsumed:
                    self.unconsumed.remove(text)
                elif self.unconsumed:
                    self.unconsumed.pop(0)
                mcp = self.mcp
                if self.job is not None and mcp is not None and (mcp.answer is not None or mcp.question is not None):
                    self._deliver_partial()            # a question or card already ended the reply to the last message
                return
            for block in ((ev.get("message") or {}).get("content") or []):
                if isinstance(block, dict) and block.get("type") == "tool_result":
                    if ev.get("parent_tool_use_id") is None:
                        self._call_answered(block)
                    self._tool_done(block)
            return
        if t == "assistant":
            parent = ev.get("parent_tool_use_id")
            model = (ev.get("message") or {}).get("model")
            if parent is not None:
                # A sub-agent's own steps: its parent Task step stands for them. Its model is ITS OWN (Owlka #896).
                c = self.calls.get(str(parent))
                if c is not None and isinstance(model, str) and model.strip():
                    c["model"] = model.strip()
                return
            if isinstance(model, str) and model.strip() and not model.startswith("<"):
                self.live_model = model.strip()
            if self.job is None:
                # A turn the session started BY ITSELF: a background shell or sub-agent it launched has finished and
                # Claude Code woke it. It gets a job, so what it does and says is shown.
                self.service._continue_session(self, None)
            for block in ((ev.get("message") or {}).get("content") or []):
                if not isinstance(block, dict):
                    continue
                if block.get("type") == "text" and str(block.get("text") or "").strip():
                    self.texts.append(str(block["text"]).strip())
                elif block.get("type") == "tool_use":
                    self._tool_started(block)
            if self.job is not None:
                self.job.live_text = ""
            return
        if t == "result":
            await self._on_result(ev)

    def _flush_progress(self) -> None:
        """Prose written before a tool step is progress, shown as it happens."""
        if self.texts and self.job is not None:
            text = "\n\n".join(self.texts)
            self.thread.say(ROLE_ASSISTANT, text, payload={"kind": "progress", "source": "session",
                                                           "job_id": self.job.id})
            self.job.note = text.splitlines()[0][:160]
            self.service.threads.save(self.thread)
        self.texts = []

    def _tool_started(self, block: dict[str, Any]) -> None:
        self._flush_progress()
        name = str(block.get("name") or "")
        call_id = str(block.get("id") or "")
        if call_id:
            inp = block.get("input") if isinstance(block.get("input"), dict) else {}
            agent = name in SUBAGENT_TOOL_NAMES
            desc = inp.get("description") if agent else ""
            m = inp.get("model") if agent else None
            self.calls[call_id] = {"name": name[:64], "agent": agent, "started_at": time.time(),
                                   "description": desc.strip()[:200] if isinstance(desc, str) else "",
                                   "model": m.strip() if isinstance(m, str) and m.strip() else None}
        if name.startswith(f"mcp__{self.MCP_CLASS.server_name}__"):
            # The product's own tools are recorded by its MCP server; tracked here only so a long one counts as in flight.
            self.in_flight[str(block.get("id") or "")] = {"pp": True}
            return
        entry = {"tool": name[:64], "state": "running", "message": describe(name, block.get("input"))[:300]}
        self.in_flight[str(block.get("id") or "")] = entry
        if self.job is not None:
            entry["note"] = self.job.note
            self.job.steps.append(entry)

    def _call_answered(self, block: dict[str, Any]) -> None:
        """A main-session call got its result. Over, unless it is a sub-agent that was launched into the background:
        that one runs on until its `task_notification`."""
        call_id = str(block.get("tool_use_id") or "")
        c = self.calls.get(call_id)
        if c is None:
            return
        if c.get("agent") and is_async_launch_result(result_text(block.get("content"))):
            c["background"] = True
            return
        self.calls.pop(call_id, None)

    def activity(self) -> dict[str, Any]:
        """THE REFERENCE APP'S STATUS BLOCK, as facts (the phone words them exactly as the reference app's
        `SummaryStatusTail.wireFacts` does): "Working · 4m 48s", "Replied 4m ago", "1 task running (1 agent)", "Opus
        agent: <what it is doing>", "Main agent: Opus 5.5". Times are epoch seconds so the phone's clock ticks
        between polls."""
        calls = list(self.calls.values())
        agents = [c for c in calls if c.get("agent")]
        d = thread_times(self.thread)
        job = self.job
        d.update({"working": job is not None,
                  "turn_started_at": round(self.started_job_at(job), 1) if job is not None else None,
                  "tasks": len(calls), "agents": len(agents),
                  "agents_detail": [{"description": c.get("description") or "", "model": c.get("model"),
                                     "started_at": round(float(c.get("started_at") or 0.0), 1)} for c in agents],
                  "model": self.live_model or self.model})
        return d

    def _tool_done(self, block: dict[str, Any]) -> None:
        entry = self.in_flight.pop(str(block.get("tool_use_id") or ""), None)
        if entry is None or entry.get("pp"):
            return
        text = result_text(block.get("content"))
        refused = bool(block.get("is_error")) and was_refused(text)
        entry["state"] = "refused" if refused else "done"
        words = ("Refused by the safety check: " if refused else "Ran: ") + entry["message"]
        if refused and text.strip():
            words += " (" + text.strip().splitlines()[0][:200] + ")"
        self.thread.say(ROLE_TOOL, words[:600], tool=entry["tool"], payload={"ok": not refused, "message": words[:600]})
        self.service.threads.save(self.thread)

    async def _on_result(self, ev: dict[str, Any]) -> None:
        raw = str(ev.get("result") or "")
        if ev.get("is_error") and self.is_exhausted(raw) and not self.stopping:
            if await self._switch_account():
                return
            nxt = self.fallback(self.model)
            if nxt and await self._rung_down(nxt[0]):
                return
        if self.stopping:
            self.unconsumed = []                    # an interrupt drops what was queued behind it
        if self.unconsumed:
            self._deliver_partial()
            return
        await self._finish(ev)

    def _deliver_partial(self) -> None:
        mcp = self.mcp
        ans = mcp.combined() if mcp is not None else None
        if mcp is not None and mcp.question is not None:
            q = mcp.question
            ans = {"text": ((ans or {}).get("text", "") + "\n\n" + str(q.get("question") or "")).strip()}
        text = (ans or {}).get("text") or "\n\n".join(self.texts)
        if text.strip():
            text = clip_turn(text.strip())             # whole: was cut at 6,000 characters
            # `partial`: this answers the messages taken in so far, not the whole job; `unanswered` reads it that way.
            self.thread.say(ROLE_ASSISTANT, text, payload={"kind": "answer", "text": text, "findings": [],
                                                           "job_id": self.job.id, "partial": True})
            self.service.threads.save(self.thread)
        self.texts = []
        if mcp is not None:
            mcp.answers, mcp.answer, mcp.question = [], None, None

    async def _respawn_with_pending(self) -> bool:
        pending = list(self.unconsumed) or ["Carry on with what I asked."]
        self.quiet_exit = True
        try:
            await self.close()
        finally:
            self.quiet_exit = False
        try:
            await self._spawn(resume=True)
            self.unconsumed = []
            for text in pending:
                self.unconsumed.append(text)
                await self._write(text)
        except self.START_ERRORS:
            return False
        return True

    async def _switch_account(self) -> bool:
        """The allowance ran out on this account: the product's next one, same session and model."""
        try:
            switched = await self.next_account()
        except Exception:                           # noqa: BLE001 - no account switch: the model ladder applies
            log.exception("account switch failed")
            switched = False
        if not switched:
            return False
        log.info("chat session allowance exhausted; switched account, same session")
        return await self._respawn_with_pending()

    async def _rung_down(self, model: str) -> bool:
        """The allowance ran out: the next model down Owlka's ladder, same session, the unanswered message again."""
        log.info("chat session allowance exhausted on %s; moving to %s", self.model, model)
        self.model = model
        return await self._respawn_with_pending()

    async def _finish(self, ev: dict[str, Any]) -> None:
        job, svc, mcp = self.job, self.service, self.mcp
        if job is None:
            return
        obs = self.obs or self.new_observer()
        if mcp is not None:
            self.finish_extras()
        question = mcp.question if mcp is not None else None
        answer = mcp.combined() if mcp is not None else None
        prose = "\n\n".join(self.texts).strip()
        self.texts = []
        try:
            if question is not None:
                if answer is not None:
                    self.thread.say(ROLE_ASSISTANT, clip_turn(answer["text"]), payload={"kind": "progress",
                                                                                         "source": "session"})
                svc._ask(job, self.thread, obs, question)
            elif answer is not None:
                await svc._answer_now(job, self.thread, obs, self.ctx, answer)
            elif prose:
                await svc._answer_now(job, self.thread, obs, self.ctx, {"text": prose, "findings": []})
            elif self.stopping:
                await svc._answer_now(job, self.thread, obs, self.ctx, {"text": STOPPED_TEXT, "findings": []})
            elif ev.get("is_error"):
                svc._fail(job, self.thread, obs, "Claude stopped with an error: " + (str(ev.get("result") or "")[:200]
                                                                                    or "no reason given") + ".",
                          "Send your message again to carry on.")
            else:
                await svc._answer_now(job, self.thread, obs, self.ctx, {"text": "Done.", "findings": []})
        finally:
            self._end()

    @staticmethod
    def started_job_at(job: Any) -> float:
        return float(getattr(job, "created", 0.0) or 0.0)

    def _end(self) -> None:
        if self.unconsumed and self.alive and not self.stopping:
            # A follow-up was written while this job's answer was being published: it gets a job of its own.
            old = self.job
            if self.done is not None and not self.done.done():
                self.done.set_result(True)
            self.service._continue_session(self, old)
            return
        self.job, self.stopping, self.in_flight = None, False, {}
        # A plain call cannot outlive its turn (an interrupt that never answered it would leave "1 task running" for good);
        # a sub-agent launched into the background can, and stays until its task_notification.
        self.calls = {k: c for k, c in self.calls.items() if c.get("background")}
        self.thread.job_id = None
        self.last_active = time.time()
        self.service.threads.save(self.thread)
        if self.done is not None and not self.done.done():
            self.done.set_result(True)
        self.service._session_idle(self)

    def _end_failed(self, reason: str, fix: str) -> None:
        job = self.job
        if job is not None:
            self.service._fail(job, self.thread, self.obs or self.new_observer(), reason, fix)
        self._end()

    def _forget(self, proc: Any) -> None:
        """The process has exited: its record goes (only if it is still this pid's; a newer spawn wrote its own)."""
        forget = getattr(self.service, "forget_process", None)
        if (callable(forget) and proc is not None and getattr(proc, "returncode", None) is not None
                and isinstance(getattr(proc, "pid", None), int)):
            forget(self.thread.id, proc.pid)

    async def _revive(self) -> bool:
        """The process died under a running job and nobody asked for it: resume the same session and tell it to carry
        on, with every message it had not yet taken in. True if it is running again."""
        if (self.revives >= MAX_REVIVES or not self.saw_init or not self.thread.session_started
                or getattr(self.service, "_stopping", False)):
            return False                             # the product is stopping: it resumes this tab when it starts
        self.revives += 1
        pending = list(self.unconsumed)
        self.unconsumed, self.in_flight = [], {}
        log.warning("chat session %s's claude stopped mid-turn; resuming it (%d of %d)", self.thread.id, self.revives,
                    MAX_REVIVES)
        if self.job is not None:
            self.job.note = "Claude stopped unexpectedly; carrying on from where it was."
        try:
            await self._spawn(resume=True)
            for text in [REVIVE_NOTE, *pending]:
                self.unconsumed.append(text)
                await self._write(text)
            return True
        except self.START_ERRORS:
            self.unconsumed = pending
            return False

    async def _on_exit(self, proc: Any) -> None:
        self.thread.session_live = False
        self.calls = {}                              # the process is gone, and every call and sub-agent with it
        if self.quiet_exit or (self.closing and self.job is None):
            return
        if self.closing and self.job is not None and not self.stopping:
            # A message arrived just as an idle session was being closed: it is in `unconsumed`; resume and give it.
            pending = list(self.unconsumed) or ["Carry on."]
            self.unconsumed = []
            try:
                await self._spawn(resume=bool(self.thread.session_started))
                for text in pending:
                    self.unconsumed.append(text)
                    await self._write(text)
                return
            except self.START_ERRORS:
                pass
        if self.job is None:
            return                                   # an idle process ended; the next message resumes it
        if not self.saw_init and self.thread.session_started and any("No conversation found" in l for l in self.err_tail):
            # Its Claude session file is gone (deleted, or another sign-in folder): start a new one with the history.
            self.thread.session_id, self.thread.session_started = None, False
            pending = list(self.unconsumed)
            self.unconsumed = []
            try:
                await self._spawn(resume=False)
                for text in pending or ["Carry on."]:
                    text = self.lost_session_message(text)
                    self.unconsumed.append(text)
                    await self._write(text)
                self.thread.session_started = True
                return
            except self.START_ERRORS:
                pass
        if self.stopping:
            self.unconsumed = []
            await self._finish({"is_error": False})
            return
        if not self.ending and await self._revive():
            return
        why = (self.err_tail[-1][:200] if self.err_tail else "") or "no reason given"
        self.unconsumed = []
        self._end_failed("The assistant stopped unexpectedly (" + why + ").",
                         "Send a message to carry on: it remembers everything so far.")

    # ---- the watch ---------------------------------------------------------------------------------------------
    async def has_background_work(self) -> bool:
        """Background work the session started, which closing it would kill: a sub-agent launched into the background (it
        runs INSIDE Claude Code, so only the stream shows it; the reference app's `background_agents` rule) or a child
        process such as a `run_in_background` shell or a server. Its own MCP servers are not work: counting them kept
        every tab open for ever and `/v1/chat/quiet` busy, so a hub deploy waited for a quiet moment that never came.
        ON THE EVENT LOOP: `calls` is only ever read here, where the stream mutates it; only `ps` goes to a thread."""
        if self.proc is None or not self.alive:
            return False
        if self.background_agents():
            return True
        return await asyncio.to_thread(self.has_children)

    def background_agents(self) -> int:
        """Sub-agents launched into the background and still running. Call it on the event loop (it reads `calls`)."""
        return sum(1 for c in list(self.calls.values()) if c.get("background"))

    def has_children(self) -> bool:
        """A child process that is real work (a `run_in_background` shell, a server), not one of the session's own MCP
        servers. Blocking (`ps`), and it never touches `calls`: safe on a worker thread."""
        if self.proc is None or sys.platform == "win32":
            return False
        return osops.has_children(self.proc.pid, self.is_mcp_server)

    def is_mcp_server(self, pid: int, command: str) -> bool:
        """One of the session's own MCP servers. Mainly: the same process (pid AND command line, so a reused pid is not mistaken
        for one) it already had at its first `init`. The configured command line catches only a server that is still running
        its configured program (on the user's Mac, link fetch): the memory and connector wrappers hand over to Python, whose
        command line no longer matches the config."""
        return (pid, command) in self.mcp_pids or runs_mcp_command(command, self.mcp_commands)

    def stalled(self, now: float) -> bool:
        """Silent for ``STALL_S`` since its last output, or since it was given this job (``_begin`` restarts the clock),
        with nothing in flight."""
        return (self.job is not None and self.alive and not self.in_flight and self.hook_running == 0
                and now - self.last_output > STALL_S)


class _NoObserver:
    """A product with no measurements still hands its tools an `observe` and the service a list."""

    def __init__(self) -> None:
        self.rows: list[Any] = []

    def add(self, *a: Any, **k: Any) -> None:
        return None

    def refs(self) -> dict[str, Any]:
        return {}

    def to_list(self) -> list[dict[str, Any]]:
        return []


def _kill(p: Any) -> None:
    """The process's whole group (it was started in its own), then the process itself."""
    osops.kill_tree(p.pid, proc=p)
    try:
        p.kill()
    except (OSError, ProcessLookupError):
        pass
