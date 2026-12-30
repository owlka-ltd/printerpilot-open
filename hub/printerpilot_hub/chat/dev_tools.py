"""PrinterPilot developing itself from its own chat: the hub's side of devd (plan Phase 1, slice 1a).

devd is a separate job runner on this Mac (LaunchAgent `com.example.printerpilot-devd`, loopback port 8096).
It holds the job; the hub and the phone only view it. These tools are how a conversation asks it for things:

  answer_change(job_id, text)     answer a question devd's developer asked
  change_status(job_id?)          what devd is doing
  release_change()                release merged hub changes (the same as answering the release question)
  stop_dev() / start_dev()        the kill switch, from chat

NO NEW JOBS (the user's "one route"). A change to PrinterPilot is no longer a devd job: the
chat's ``hand_to_owlka`` (``claude_tab``) passes it to a visible Owlka tab, which writes, reviews, merges and deploys it the normal
Owlka way. ``request_change`` and ``follow_up_change`` are gone; the tools left here look after jobs devd already has, and devd
refuses a new one. devd's deploy command is unchanged.

WHO GETS THEM. Only when developer mode is on (`<config>/developer.json` {"developer_mode": true}, which only
exists on the owner's own Mac) AND the caller is the hub's owner. On a claimed hub every authenticated caller is
already the owner's device (a token is only minted for the owner; a relay phone was paired from the Mac), but an
account-bound token is re-checked against the CURRENT owner so a reset hub does not keep honouring an old one.
A customer's hub has no developer.json, so these tools do not exist there at all.

THE RELEASE / ANSWER REPLIES ARE DETERMINISTIC. When devd's question is pending in a thread, the customer's
next message is routed by `route_pending` in plain code, not by the model: "Release" releases, "Not yet"
holds, and any reply to a developer's question goes to it verbatim. A model never decides a deploy.
"""
from __future__ import annotations

import asyncio
import json
import os
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from .tools import ChatTool, ChatToolContext, ChatToolResult

TOKEN_HEADER = "X-PrinterPilot-Devd"
RELEASE_WORDS = {"release", "release it", "yes", "yes release", "go", "go ahead", "ship it", "deploy", "do it"}
HOLD_WORDS = {"not yet", "no", "hold", "wait", "later", "not now"}


def _config_path() -> Path:
    from .. import paths
    return paths.config_dir() / "developer.json"


def token_path() -> Path:
    v = os.environ.get("PRINTERPILOT_DEVD_TOKEN_FILE")
    return Path(v).expanduser() if v else Path.home() / ".claude/printerpilot-devd/token"


def developer_settings() -> dict:
    try:
        d = json.loads(_config_path().read_text())
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def developer_mode_on() -> bool:
    return developer_settings().get("developer_mode") is True


def devd_url() -> str:
    return str(developer_settings().get("devd_url") or "http://127.0.0.1:8096")


def read_token() -> str | None:
    try:
        t = token_path().read_text().strip()
        return t or None
    except OSError:
        return None


class DevdUnavailable(Exception):
    pass


def _call(method: str, path: str, body: dict | None = None, timeout: float = 10.0) -> dict:
    token = read_token()
    if not token:
        raise DevdUnavailable("devd has never run on this Mac (no token)")
    req = urllib.request.Request(devd_url() + path, method=method,
                                 data=None if body is None else json.dumps(body).encode())
    req.add_header(TOKEN_HEADER, token)
    req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            d = json.loads(e.read() or b"{}")
        except ValueError:
            d = {}
        return {"ok": False, "status": e.code, "reason": d.get("reason") or f"devd answered {e.code}"}
    except (OSError, urllib.error.URLError) as e:
        raise DevdUnavailable(str(e)) from e


async def devd(method: str, path: str, body: dict | None = None) -> dict:
    return await asyncio.to_thread(_call, method, path, body)


_DOWN = ("The developer service (devd) is not running on this Mac, so I cannot start or change any PrinterPilot "
         "development right now. Nothing was changed.")


# ---- the tools -----------------------------------------------------------------------------------------------
async def _answer_change(ctx: ChatToolContext, args: dict) -> ChatToolResult:
    try:
        r = await devd("POST", f"/v1/jobs/{args['job_id']}/answer", {"text": args["text"]})
    except DevdUnavailable:
        return ChatToolResult(False, _DOWN)
    if r.get("ok") is False:
        return ChatToolResult(False, r.get("reason", "devd refused that answer."))
    return ChatToolResult(True, "Passed your answer to the developer; it carries on from there.")


async def _change_status(ctx: ChatToolContext, args: dict) -> ChatToolResult:
    jid = args.get("job_id")
    try:
        r = await devd("GET", f"/v1/jobs/{jid}" if jid else "/v1/jobs")
    except DevdUnavailable:
        return ChatToolResult(False, _DOWN)
    if jid:
        j = r.get("job") or {}
        ev = [e["text"] for e in (r.get("events") or []) if e.get("kind") == "said"][-5:]
        return ChatToolResult(True, f"Change {jid} is {j.get('state', 'unknown')}.", data={"job": j, "recent": ev})
    rows = [{"id": j["id"], "state": j["state"], "request": j["request"][:120]} for j in r.get("jobs") or []][:10]
    return ChatToolResult(True, f"{len(rows)} recent change(s).",
                          data={"jobs": rows, "kill_switch": r.get("kill_switch"),
                                "deploy_blocked": r.get("deploy_blocked")})


async def _release(ctx: ChatToolContext, args: dict) -> ChatToolResult:
    try:
        r = await devd("POST", "/v1/release", {"thread_id": ctx.thread_id})
    except DevdUnavailable:
        return ChatToolResult(False, _DOWN)
    return ChatToolResult(bool(r.get("ok")), r.get("message") or r.get("reason") or "")


async def _stop(ctx: ChatToolContext, args: dict) -> ChatToolResult:
    try:
        r = await devd("POST", "/v1/stop", {})
    except DevdUnavailable:
        return ChatToolResult(True, "devd is not running, so no development is happening.")
    return ChatToolResult(True, r.get("message", "Dev work is stopping."))


async def _start(ctx: ChatToolContext, args: dict) -> ChatToolResult:
    try:
        r = await devd("POST", "/v1/resume", {})
    except DevdUnavailable:
        return ChatToolResult(False, _DOWN)
    return ChatToolResult(True, r.get("message", "Dev work is back on."))


TOOLS = (
    ChatTool("answer_change", "Pass the owner's answer to a question a development job asked.",
             {"type": "object", "properties": {"job_id": {"type": "string"}, "text": {"type": "string"}},
              "required": ["job_id", "text"]}, _answer_change),
    ChatTool("change_status", "What PrinterPilot's development jobs are doing (one job, or all recent ones).",
             {"type": "object", "properties": {"job_id": {"type": "string"}}}, _change_status),
    ChatTool("release_change", "Release merged PrinterPilot hub changes to the hub, when the owner says to release.",
             {"type": "object", "properties": {}}, _release),
    ChatTool("stop_dev", "Stop all PrinterPilot development work now (the owner says 'stop dev').",
             {"type": "object", "properties": {}}, _stop),
    ChatTool("start_dev", "Turn PrinterPilot development back on after stop_dev (the owner says 'start dev').",
             {"type": "object", "properties": {}}, _start),
)


# ---- deterministic replies to devd's pending question --------------------------------------------------------
def _norm(s: str) -> str:
    return " ".join("".join(c for c in s.lower() if c.isalnum() or c.isspace()).split())


async def route_pending(pending: dict | None, message: str, thread_id: str | None = None) -> str | None:
    """If the pending question is devd's, act on the reply in plain code and return what to tell the user. None
    means "not devd's question, or a reply this cannot route": the model handles the turn as usual."""
    if not isinstance(pending, dict) or not pending.get("devd_kind"):
        return None
    kind, msg = pending["devd_kind"], _norm(message)
    try:
        if kind == "release":
            if msg in RELEASE_WORDS:
                r = await devd("POST", "/v1/release", {"job_ids": pending.get("devd_jobs")})
                return r.get("message") or r.get("reason") or "Asked devd to release."
            if msg in HOLD_WORDS:
                r = await devd("POST", "/v1/hold", {})
                return r.get("message") or "Holding. Say 'release' when you want it live."
            return None
        if kind == "answer" and pending.get("devd_job"):
            r = await devd("POST", f"/v1/jobs/{pending['devd_job']}/answer", {"text": message})
            if r.get("ok") is False:
                return f"devd could not take that answer: {r.get('reason')}"
            return "Passed your answer to the developer; it carries on from there."
        if kind == "retry" and pending.get("devd_job"):
            # "Try again" is a NEW piece of work, and new work goes to the reference app now: the model passes it
            # on with hand_to_owlka (it has the conversation). Only "drop" is answered here.
            if msg.startswith("drop"):
                return "Dropped. Nothing on the live hub changed."
            return None
    except DevdUnavailable:
        return _DOWN
    return None
