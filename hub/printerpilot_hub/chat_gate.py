"""Owlka's approval checks in front of the agent engine: finding, proving and wiring the ``printerpilot-gate`` binary.

It lives OUTSIDE ``chat/`` on purpose, like ``mcp_turn.py``: ``test_chat_full_claude`` bans ``subprocess`` from every
``chat/`` module so a conversation reaches a model only through the provider seam. The self-test here starts no model.

The binary (``hub/gate``, Rust) is built from the desktop app's
own approval crates at a pinned rev, so every verdict is Owlka's: reversible and read-only steps pass with no reviewer,
Owlka's single Opus reviewer judges the rest in ASSISTED mode, anything it will not pass goes back to the agent with its
concern, and only money cards. This module decides only whether the gate is there and working, and writes the hook entry.

NO GATE, NO AGENT ENGINE. ``agent_engine.engine_wanted`` asks ``ready()`` before choosing the agent engine at all. A hub
with no binary, or one whose self-test fails, uses the step-by-step assistant, which has no shell. So no turn ever runs the
full-power tools without Owlka's judge in front of them.

FAIL CLOSED AT EVERY LAYER. Claude Code RUNS a tool when a hook crashes, cannot start or times out. So: the binary turns a
panic or unreadable input into a deny and denies by itself at 240 s, under the 300 s timeout set here; and the command line
below exits 2 (which Claude Code treats as a block) when the binary did not answer at all, e.g. it was deleted mid-turn.

THREAT MODEL: accidents, not a deceptive model (the card bar). The sandbox, the printer-host hook and the executor are the
walls that hold whatever this says.
"""
from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from claude_tab import gate as _tab
from claude_tab.gate import (CAN_ASK, CARD_ID, STEP_NAMES, Ready,  # noqa: F401
                             allow_asking, decisions_offset, extra_bin_dirs, find_card, step_words, write_brief)
from claude_tab.gate import _load  # noqa: F401

from . import hostos, paths
from .llm import claude_locate

# The shared engine's few OS calls go through PrinterPilot's Windows-aware layer. Installed here as well as in chat/thread.py
# so a script that imports only this module (answering a card) still gets access-list privacy on Windows.
_tab_osops = __import__("claude_tab.osops", fromlist=["install"])
_tab_osops.install(make_private=lambda p, created_private=False: hostos.make_private(p, created_private=created_private),
                   kill_tree=lambda pid, proc=None: hostos.kill_process_tree(pid, proc=proc),
                   run=lambda argv, **kw: hostos.run(argv, **kw))

log = logging.getLogger("printerpilot.chat_gate")

BINARY = "printerpilot-gate"
ENV_BIN = "PRINTERPILOT_GATE_BIN"
HOOK_TIMEOUT_S = 300                 # the binary's own watchdog denies at 240 s, inside this
SELF_TEST_TIMEOUT_S = 20
READY_TTL_S = 600.0
NO_ANSWER = "The PrinterPilot safety check did not answer, so this step was not run."


def binary_name(platform: str | None = None) -> str:
    """``printerpilot-gate`` on a Mac, ``printerpilot-gate.exe`` on Windows (built for x86_64-pc-windows-msvc, see
    ``hub/installer/windows/build-gate.ps1``)."""
    return BINARY + (".exe" if (platform or sys.platform) == "win32" else "")


def candidates() -> list[Path]:
    """Where the binary may be, in order: an explicit override, the app bundle (``bin/`` beside the bundled Python, see
    ``hub/installer/build_app.sh``), then the hub's own data folder (how it is installed on a Mac that runs from source)."""
    return candidates_for(os.environ.get(ENV_BIN), sys.executable, paths.data_dir())


def candidates_for(override: str | None, executable: str, data_dir: Path, platform: str | None = None) -> list[Path]:
    out: list[Path] = []
    name = binary_name(platform)
    if override:
        out.append(Path(override).expanduser())
    try:
        # Mac bundle: <root>/python/bin/python3 -> <root>/bin. Windows payload (W5): <root>\python\python.exe -> <root>\bin.
        up = 1 if (platform or sys.platform) == "win32" else 2
        out.append(Path(executable).resolve().parents[up] / "bin" / name)
    except (IndexError, OSError):
        pass
    out.append(data_dir / "bin" / name)
    return out


def find_binary() -> Path | None:
    for p in candidates():
        if p.is_file() and os.access(p, os.X_OK):
            return p
    return None


_cache: dict[tuple[str, str], tuple[float, Ready]] = {}
_last_logged: dict[str, str] = {}


def _say_once(key: str, line: str) -> None:
    if _last_logged.get(key) != line:
        _last_logged[key] = line
        log.warning("%s", line)


def ready(claude_binary: str | None, *, now: float | None = None) -> Ready:
    """Is the gate here and working? Cached for ten minutes per (binary, claude), so a turn does not pay for a spawn."""
    now = time.monotonic() if now is None else now
    b = find_binary()
    if b is None:
        r = Ready(False, why="the safety check program is not installed")
        _say_once("ready", f"Full-power chat is off: {r.why}. Looked in: "
                  + ", ".join(str(p) for p in candidates()) + ".")
        return r
    key = (str(b), claude_binary or "")
    hit = _cache.get(key)
    if hit and now - hit[0] < READY_TTL_S:
        return hit[1]
    env = dict(os.environ)
    if claude_binary:
        env["OWLKA_EXTRA_BIN_DIRS"] = extra_bin_dirs(claude_binary)
    old = windows_claude_too_old(claude_binary)
    if old:
        r = Ready(False, str(b), old)
        _cache[key] = (now, r)
        _say_once("ready", f"Full-power chat is off: {r.why}.")
        return r
    try:
        p = hostos.run([str(b), "self-test"], capture_output=True, text=True, timeout=SELF_TEST_TIMEOUT_S, env=env)
        d = json.loads(p.stdout.strip().splitlines()[-1]) if p.stdout.strip() else {}
    except (OSError, subprocess.TimeoutExpired, ValueError, IndexError) as e:
        d, p = {}, None
        why = f"the safety check program did not start ({type(e).__name__})"
    else:
        why = ("" if d.get("ok") else
               "the safety check could not find Claude for its reviewer" if d.get("judge_ok")
               else "the safety check failed its own test")
    r = Ready(bool(d.get("ok")) and p is not None and p.returncode == 0, str(b), why,
              str(d.get("reviewer_cli") or ""))
    _cache[key] = (now, r)
    _say_once("ready", "Full-power chat is on, behind Owlka's safety check." if r.ok
              else f"Full-power chat is off: {r.why}.")
    return r


TOO_OLD = ("this copy of Claude Code is too old to run PrinterPilot's safety check on Windows (it needs 2.1.308 or newer). "
           "Update Claude Code and ask again")


def windows_claude_too_old(claude_binary: str | None, *, platform: str | None = None) -> str:
    """On Windows the safety check is wired as a program plus an argument list (see ``hook_entry``), which a Claude Code build
    must know to run it. A build that does not would ignore the arguments and the check would never judge anything, so the
    full-power chat stays off for it. Empty string = fine, and always fine on a Mac (the line it has always used)."""
    if not claude_locate.is_windows(platform) or not claude_binary:
        return ""
    try:
        p = hostos.run(claude_locate.launch_argv(claude_binary, "--version", platform=platform), capture_output=True,
                       text=True, timeout=SELF_TEST_TIMEOUT_S)
        text = (p.stdout or "") + (p.stderr or "")
    except (OSError, subprocess.SubprocessError):
        return "Claude Code could not be asked for its version"
    return "" if claude_locate.reads_exec_hooks(text) else TOO_OLD


def clear_cache() -> None:
    _cache.clear()
    _last_logged.clear()


def forget_thread(thread_id: str) -> None:
    """A deleted conversation takes its gate folder with it: the commands it ran, its cards and any unused yes."""
    _tab.forget_thread(paths.data_dir() / "chat_gate", thread_id)


def thread_dir(thread_id: str) -> Path:
    """One conversation's gate folder: its brief, the refusals the agent may put to the customer, money cards, the
    customer's yeses and every decision. Per conversation, because a yes arrives after the turn that asked has ended."""
    return _tab.thread_dir(paths.data_dir() / "chat_gate", thread_id)


def hook_command(binary: str, d: Path, claude_binary: str | None) -> str:
    """The command line Claude Code runs. A missing or killed binary gives a non-zero status with no answer, and the
    ``||`` turns that into exit 2, a block. A normal run (a pass prints nothing, a deny prints JSON) exits 0 untouched."""
    return _tab.hook_command(binary, d, claude_binary, no_answer=NO_ANSWER)


def hook_entry(binary: str, d: Path, claude_binary: str | None, *, platform: str | None = None) -> dict[str, Any]:
    """Every tool. The binary itself lets the hub's own ``mcp__pp__*`` tools through: they carry their own gate.

    WINDOWS (W6) has NO COMMAND LINE: the hook is a program and a list of arguments, which Claude Code starts without any
    shell. Claude Code on Windows runs a hook string through Git Bash when it is installed and PowerShell when not, and no
    string is right for both, cmd and bash: a quoted path with a space breaks PowerShell (a command that is only a quoted
    string starts no program), ``||`` and ``{ ...; }`` are not cmd, ``$VAR`` and ``'`` are not cmd. With ``args`` there is
    nothing to quote, so a folder with spaces or an accent in the customer's name needs no care. ``onFailure: "block"`` is
    the ``|| exit 2`` of the Mac line: a gate that cannot start, or ends with any status but 0, blocks the step instead of
    letting it run. ``OWLKA_EXTRA_BIN_DIRS`` is not prefixed here: the hook inherits Claude's environment and the provider
    sets it there (``ClaudeCLIProvider._env``)."""
    if claude_locate.is_windows(platform):
        return {"matcher": ".*", "hooks": [claude_locate.exec_hook(binary, ["hook", "--turn", str(d)], HOOK_TIMEOUT_S)]}
    return {"matcher": ".*", "hooks": [{"type": "command", "command": hook_command(binary, d, claude_binary),
                                         "timeout": HOOK_TIMEOUT_S}]}


# ---- cards -------------------------------------------------------------------
# Cards go to the user through Owlka's card server: the gate posts them and holds the step for his answer, and
# ``claude_tab.owlka_cards`` follows a card past the hold (resume on a late Approve, the outbox when Owlka is closed). The
# hub keeps no card, grant or answer of its own. A refusal the agent may send on to the user is ``refusals/<id>.json``.

# ---- every step a turn took, for the chat's "Used tools" row ------------------------------------------------------
# The hub records its own tools as it serves them (`mcp_turn`). Claude Code's built-in tools (shell, web, file reads) run
# inside the Claude process, where the hub never sees them; the gate does, and writes one line per step. Without this the
# chat said "Used tools: read printer state (1 step)" under an answer that had also run a shell command, which reads
# exactly like the assistant inventing a step it never took.

def builtin_steps_since(d: Path, offset: int) -> list[dict[str, Any]]:
    """The built-in steps the gate saw after `offset`, in order: [{tool: plain name, step: what it was, ran: bool}]. The
    hub's own tools are left out: they are recorded already."""
    return _tab.builtin_steps_since(d, offset, "mcp__pp__")
