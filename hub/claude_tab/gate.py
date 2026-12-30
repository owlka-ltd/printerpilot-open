"""Owlka's safety check in front of every step of a tab: the product-neutral half.

The gate itself is a binary (PrinterPilot's ``hub/gate``, built from the desktop app's own approval crates at a pinned rev),
run by Claude Code as a PreToolUse hook on EVERY tool. It writes into one conversation's folder:
  refusals/<id>.json a step Owlka's reviewer would not pass, with the Owlka card for it, sent to the user only if the agent
                      asks (``ask_in_owlka``);
  asks/<ask_id>.json  a card that reached Owlka's card server, watched by ``owlka_cards`` for a late answer;
  outbox/<id>.json    a card Owlka could not be reached for, sent by ``owlka_cards`` when it can be;
  notes/<id>.json     something to say in the chat once (Owlka's approvals paused, its cards switched off);
  decisions.jsonl     one line per step, for the "Used tools" row;
and reads from it: brief.json (what the person asked, Owlka's ContextBrief shape, plus who asked and the conversation's title for
the card), can_ask (this chat can route a refusal on to the user), can_hand_off (this chat has ``hand_to_owlka``, so system work is
pointed there).

CARDS GO TO OWLKA: the app has no card, grant or answer of its own any more.

This module reads and writes those files and builds the hook entry. Which binary, and whether it passed its self-test, is
the product's (PrinterPilot: ``chat_gate.ready``). FAIL CLOSED: the hook line exits 2 (a block) when the binary gives no
answer at all, and the binary turns its own failures into a deny.
"""
from __future__ import annotations

import json
import re
import shlex
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import osops

HOOK_TIMEOUT_S = 300                 # the binary's own watchdog denies at 240 s, inside this; the hold uses what is left
CAN_ASK = "can_ask"
CARD_ID = re.compile(r"^[0-9a-f]{12}-[0-9a-f]{8}$")
STEP_NAMES = {"Bash": "shell", "WebSearch": "web_search", "WebFetch": "read_web_page", "Read": "read_file",
              "Grep": "search_in_files", "Glob": "find_files"}


@dataclass(frozen=True)
class Ready:
    ok: bool
    binary: str = ""
    why: str = ""
    reviewer_cli: str = ""


def safe_id(thread_id: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]", "_", str(thread_id))[:80] or "_"


def thread_dir(base: Path, thread_id: str) -> Path:
    """One conversation's gate folder under ``base``. Per conversation, because a yes arrives after the turn that asked."""
    d = Path(base) / safe_id(thread_id)
    d.mkdir(parents=True, exist_ok=True)
    return d


def forget_thread(base: Path, thread_id: str) -> None:
    shutil.rmtree(Path(base) / safe_id(thread_id), ignore_errors=True)


def self_test(binary: str, env: dict[str, str] | None = None, timeout: float = 20) -> Ready:
    """Run ``<binary> self-test``: the judge loads and Owlka's reviewer can find ``claude``."""
    try:
        p = osops.run([binary, "self-test"], capture_output=True, text=True, timeout=timeout, env=env)
        d = json.loads(p.stdout.strip().splitlines()[-1]) if p.stdout.strip() else {}
    except (OSError, subprocess.TimeoutExpired, ValueError, IndexError) as e:
        return Ready(False, binary, f"the safety check program did not start ({type(e).__name__})")
    why = ("" if d.get("ok") else "the safety check could not find Claude for its reviewer" if d.get("judge_ok")
           else "the safety check failed its own test")
    return Ready(bool(d.get("ok")) and p.returncode == 0, binary, why, str(d.get("reviewer_cli") or ""))


def write_brief(d: Path, transcript: list[dict[str, Any]], person_role: str = "customer", *, asked_by: str = "",
                thread_title: str = "") -> None:
    """What the reviewer reads as "the last five turns": the person's latest message and the latest few things said. Also
    who asked and what the conversation is called, which the gate puts on an Owlka card (Owlka shows them as the tab)."""
    def text(m: dict[str, Any]) -> str:
        return str(m.get("text") or m.get("content") or "").strip()
    asked = [text(m) for m in transcript if m.get("role") == person_role and text(m)]
    recent = [f"{m.get('role')}: {text(m)[:300]}" for m in transcript[-5:] if text(m)]
    brief = {"user_goal": (asked[-1] if asked else "")[:1500], "recent_why": "", "recent_activity": recent,
             "asked_by": str(asked_by or "")[:80], "thread_title": str(thread_title or "")[:120]}
    tmp = d / ".brief.tmp"
    tmp.write_text(json.dumps(brief), encoding="utf-8")
    tmp.replace(d / "brief.json")


def extra_bin_dirs(claude_binary: str | None) -> str:
    """The folder of the ``claude`` the product uses, so Owlka's reviewer finds the SAME one (OWLKA_EXTRA_BIN_DIRS)."""
    return str(Path(claude_binary).parent) if claude_binary else ""


def hook_command(binary: str, d: Path, claude_binary: str | None, *, extra_args: tuple[str, ...] = (),
                 no_answer: str = "The safety check did not answer, so this step was not run.") -> str:
    """The command line Claude Code runs. A missing or killed binary gives a non-zero status with no answer, and the
    ``||`` turns that into exit 2, a block. A normal run (a pass prints nothing, a deny prints JSON) exits 0."""
    env = f"OWLKA_EXTRA_BIN_DIRS={shlex.quote(extra_bin_dirs(claude_binary))} " if claude_binary else ""
    args = "".join(" " + shlex.quote(a) for a in extra_args)
    return (f"{env}{shlex.quote(binary)} hook --turn {shlex.quote(str(d))}{args} "
            f"|| {{ echo {shlex.quote(no_answer)} >&2; exit 2; }}")


def hook_entry(binary: str, d: Path, claude_binary: str | None, *, extra_args: tuple[str, ...] = (),
               no_answer: str = "The safety check did not answer, so this step was not run.") -> dict[str, Any]:
    """Every tool (a Mac). The binary itself passes the product's own MCP tools: they carry their own gate."""
    return {"matcher": ".*", "hooks": [{"type": "command", "timeout": HOOK_TIMEOUT_S,
                                         "command": hook_command(binary, d, claude_binary, extra_args=extra_args,
                                                                 no_answer=no_answer)}]}


# ---- refusals the agent may send on to the user ------------------------------------------------------------------------
def allow_asking(d: Path) -> None:
    """Tell the gate this chat can route a refusal on to the user, so a refusal may name ``ask_in_owlka``."""
    (d / CAN_ASK).touch()


CAN_HAND_OFF = "can_hand_off"


def allow_hand_off(d: Path, on: bool) -> None:
    """Tell the gate whether this chat has ``hand_to_owlka``. With it, a step the gate recognises
    as system work (a commit or push, a build or upload, launchctl, a write under ~/code or ~/.claude) is answered "this is
    Owlka work: call hand_to_owlka" instead of being judged here. Without it, nothing changes: a refusal must never name a
    tool the agent does not have."""
    p = d / CAN_HAND_OFF
    if on:
        p.touch()
    else:
        p.unlink(missing_ok=True)


def _load(d: Path, folder: str, card_id: str) -> dict[str, Any] | None:
    if not CARD_ID.match(str(card_id or "")):
        return None
    try:
        v = json.loads((d / folder / f"{card_id}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return v if isinstance(v, dict) and v.get("id") == card_id else None


def find_card(d: Path, card_id: str) -> dict[str, Any] | None:
    """A refusal the gate saved, by its id."""
    return _load(d, "refusals", card_id)


def step_words(card: dict[str, Any]) -> str:
    inp = card.get("tool_input") if isinstance(card.get("tool_input"), dict) else {}
    if card.get("tool") == "Bash" and isinstance(inp.get("command"), str):
        return inp["command"]
    return f"{card.get('tool')} {json.dumps(inp, sort_keys=True)}"


def decisions_offset(d: Path) -> int:
    try:
        return (d / "decisions.jsonl").stat().st_size
    except OSError:
        return 0


def builtin_steps_since(d: Path, offset: int, own_prefix: str = "mcp__pp__") -> list[dict[str, Any]]:
    try:
        with open(d / "decisions.jsonl", "rb") as f:
            f.seek(offset)
            lines = f.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return []
    out = []
    for line in lines:
        try:
            r = json.loads(line)
        except ValueError:
            continue
        tool = str(r.get("tool") or "")
        if not tool or tool.startswith(own_prefix):
            continue
        out.append({"tool": STEP_NAMES.get(tool, tool.removeprefix("mcp__").replace("__", "_").lower()[:40]),
                    "step": str(r.get("step") or "")[:300], "ran": r.get("out") == "pass"})
    return out
