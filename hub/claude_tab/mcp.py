"""The product's own tools, served to a tab's Claude Code session as an MCP server on loopback.

Streamable-HTTP MCP with JSON responses: ``initialize``, ``ping``, ``tools/list`` and ``tools/call``. A notification is
answered 202, a GET (server-initiated stream) 405, and a request without this server's bearer token 401. It binds
127.0.0.1 on a random port and lives as long as the tab's session.

THE REGISTRY CONTRACT (what a product hands in): ``reg.describe()`` -> [{name, use_when, arguments (JSON schema),
changes_the_printer?}], and ``await reg.call(name, args, ctx)`` -> a result with ``ok``, ``message``, ``observations``
(rows with ``to_dict()``), ``proposal`` (a card for the person, or None) and ``for_model()``. ``claude_tab.tools`` has a
small implementation; PrinterPilot has its own (``chat/tools.py``).

``submit_answer`` and the product's ask tool end the reply. ``ask_in_owlka`` sends one step Owlka's safety check refused to the user as
an Owlka card (the app chat's ``owlka-ask-owner``) and returns at once: the app shows no card of its own and holds no call open. The answer comes back through ``owlka_cards``: a resume turn on Approve.

``hand_to_owlka`` passes SYSTEM work (code, builds, releases, Mac changes) to Owlka, which opens a
visible tab for it; the outcome comes back into the conversation through ``owlka_tasks``. Offered only where the product
names the folder that work starts in (``hand_off_cwd``) and allows it (``may_hand_off``). No card: code work starts with
none, and the one card, the release, is Owlka's own.

``show_file`` puts a picture or file the agent made or found (a render, a PDF, a plate preview) into the conversation on the
person's phone: copied into the conversation's attachment store (``AttachmentStore.add_shown``) and posted as an assistant message
carrying it (payload ``images`` for a picture, ``files`` for anything else), read back through the product's own authenticated
per-conversation attachment route. Offered where the product has a store (``attachment_store``). Only a file the agent explicitly
shows leaves the Mac. The reference app's desktop ``--show-file`` (the desktop app #1208) is the same idea.
"""
from __future__ import annotations

import asyncio
import json
import logging
import secrets
from pathlib import Path
from typing import Any

from aiohttp import web

from . import gate, owlka_cards, owlka_tasks
from .thread import ROLE_ASSISTANT, ROLE_CUSTOMER, ROLE_TOOL

log = logging.getLogger("claude_tab.mcp")

SUBMIT = "submit_answer"
ASK_IN_OWLKA = "ask_in_owlka"
PROTOCOL = "2025-06-18"
MAX_TOOL_CALLS = 40

SUBMIT_SCHEMA = {
    "type": "object",
    "properties": {
        "text": {"type": "string", "description": "The answer, in plain words."},
        "findings": {"type": "array", "items": {
            "type": "object",
            "properties": {"claim": {"type": "string"},
                           "basis": {"type": "string", "enum": ["measured", "inferred"]},
                           "from": {"type": "array", "items": {"type": "string"}},
                           "implies": {"type": "object"}},
            "required": ["claim", "basis", "from"]}}},
    "required": ["text", "findings"]}

ASK_IN_OWLKA_SCHEMA = {
    "type": "object",
    "properties": {"refusal_id": {"type": "string", "description": "The refusal id the safety check gave you."},
                   "why": {"type": "string", "description": "One plain sentence: why only the owner can decide this."}},
    "required": ["refusal_id", "why"]}

HAND_TO_OWLKA = "hand_to_owlka"

HAND_TO_OWLKA_SCHEMA = {
    "type": "object",
    "properties": {
        "request": {"type": "string", "description": "What they asked for, in their words, with what they want and why. "
                                                     "Owlka's tab starts from this alone."},
        "attachments": {"type": "array", "items": {"type": "string"},
                        "description": "Files they attached that the work needs: each an attachment id from this "
                                       "conversation or a path on this Mac."},
        "title": {"type": "string", "description": "A short name for Owlka's new tab, under 40 characters."}},
    "required": ["request"]}

SHOW_FILE = "show_file"

SHOW_FILE_SCHEMA = {
    "type": "object",
    "properties": {
        "path": {"type": "string", "description": "The full path of the file on this Mac (a picture, a PDF, any file)."},
        "caption": {"type": "string", "description": "One short line shown with it, e.g. 'The plate, sliced'. Optional."}},
    "required": ["path"]}

# Places a file is never shown from: keys and credentials. An accident guard (an agent showing the wrong path), not a
# defence against an agent set on leaking: the threat model is accidents.
_SECRET_DIRS = (".ssh", ".gnupg", ".aws", ".kube", "Keychains")
_SECRET_PREFIXES = ("id_rsa", "id_ed25519", "id_ecdsa", "credentials", ".env", ".netrc")
_SECRET_SUFFIXES = (".pem", ".p12", ".p8", ".keychain", ".keychain-db", ".mobileprovision")
_PLAIN_TEXTISH = ("", ".json", ".txt", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".plist")


def looks_secret(path: Path) -> bool:
    """A key, a credentials file or a token kept as text. A picture or PDF whose name merely says "secret" or "token"
    (secret-robot.pdf) is fine, and so is a Keynote file (.key)."""
    if any(d in path.parts for d in _SECRET_DIRS):
        return True
    low = path.name.lower()
    if low.startswith(_SECRET_PREFIXES) or low.endswith(_SECRET_SUFFIXES):
        return True
    return any(w in low for w in ("token", "secret", "password")) and path.suffix.lower() in _PLAIN_TEXTISH


ASK_SCHEMA = {
    "type": "object",
    "properties": {"question": {"type": "string"}, "why_i_need_it": {"type": "string"},
                   "options": {"type": "array", "items": {"type": "string"}}},
    "required": ["question", "why_i_need_it"]}


class TurnMcp:
    """A minimal MCP server over a tool registry. Product words are class attributes, so a product subclasses it."""

    server_name = "tab"                  # the tools are mcp__<server_name>__*
    server_info_name = "claude-tab"      # what initialize reports
    product = "the app"
    person = "the customer"
    ask_tool: str | None = None          # the registry tool that asks the person a question and ends the reply
    owner = "the owner"                        # every card goes to him, through Owlka, whoever asked
    write_flag = "changes_the_printer"   # the describe() key that marks a tool that changes something outside
    write_note = " CHANGES THE PRINTER: goes through the safety gate."
    # The folder an Owlka tab for this product's system work starts in (its code). None: no hand_to_owlka at all.
    hand_off_cwd: str | None = None
    # What this product passes on, as the start of a sentence, and what it must always do itself. Empty: the engine's words.
    system_work_is = ""
    own_job = ""

    def __init__(self, reg: Any, ctx: Any, thread: Any, job: Any, save: Any, gate_dir: Path | None = None,
                 owlka: Any = None) -> None:
        self.reg, self.ctx, self.thread, self.job, self.save = reg, ctx, thread, job, save
        self.gate_dir = gate_dir
        self.owlka = owlka
        self.token = secrets.token_urlsafe(32)
        self.answer: dict[str, Any] | None = None
        self.question: dict[str, Any] | None = None
        self.calls = 0
        self._runner: web.AppRunner | None = None
        self.url = ""

    # ---- lifecycle ---------------------------------------------------------------------------------------------
    async def start(self) -> str:
        app = web.Application()
        app.router.add_post("/mcp", self._post)
        app.router.add_get("/mcp", self._no_stream)
        app.router.add_delete("/mcp", self._end_session)
        self._runner = web.AppRunner(app, access_log=None)
        await self._runner.setup()
        site = web.TCPSite(self._runner, "127.0.0.1", 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]          # noqa: SLF001 - aiohttp exposes no public accessor
        self.url = f"http://127.0.0.1:{port}/mcp"
        return self.url

    async def stop(self) -> None:
        if self._runner is not None:
            await self._runner.cleanup()
            self._runner = None

    def config(self) -> dict[str, Any]:
        return {"mcpServers": {self.server_name: {"type": "http", "url": self.url,
                                                  "headers": {"Authorization": f"Bearer {self.token}"}}}}

    # ---- protocol ----------------------------------------------------------------------------------------------
    def ask_description(self) -> str:
        return (f"Ask {self.person} something only they know. ENDS YOUR TURN: the question is shown to them and their "
                "reply starts the next turn.")

    def ask_in_owlka_description(self) -> str:
        return (f"Only after {self.product}'s safety check refused a step and gave you a refusal id, and only if "
                f"{self.owner} alone can decide it: sends that step and the safety check's concern to {self.owner} as an "
                f"Owlka card. Then STOP: when he answers, {self.product} tells you, and if he approves you run exactly that "
                "step again, unchanged. Never use it for something you can do another way.")

    def hand_to_owlka_description(self) -> str:
        keep = f"{self.own_job}\n" if self.own_job else ""
        what = self._system_work_is()
        start = (f"never do it in this chat. SYSTEM WORK IS ONLY THIS: {what}" if self.own_job else
                 f"never do it in this chat: {what[0].lower()}{what[1:]}")
        return (f"SYSTEM WORK goes here; {start}. {keep}"
                f"Owlka opens a new tab for it that {self.owner} can open, watch and "
                "steer, does it there the normal way (the release is a card to him in Owlka), and the outcome is "
                "posted back into this conversation. Use it straight away: do not look for the code first, even if "
                "you can see it from here. Pass the request in their words with what they want and why, and any files they "
                "attached. Then tell them in one short sentence that Owlka has it, and do not start the work yourself. "
                "Talking about it, reading and looking things up need none of this.")

    def _system_work_is(self) -> str:
        return self.system_work_is or (
            f"Changing {self.product}'s own code or any other code, building an app, TestFlight or any release, deploying, "
            f"and changing this Mac outside {self.product}'s own folder")

    def system_work_note(self) -> str:
        """The system prompt's paragraph on system work. Empty for a server with no
        gate folder (nothing routes there)."""
        if self.gate_dir is None:
            return ""
        what = f"{self._system_work_is()} are SYSTEM WORK."
        if self.hands_off():
            return ((f"{self.own_job}\n\n" if self.own_job else "") +
                    f"SYSTEM WORK IS NOT DONE HERE. {what} Never do it in this chat, even when you could: pass the request "
                    f"to mcp__{self.server_name}__{HAND_TO_OWLKA} straight away. Do not first look for the code or start on it, "
                    "even if you can see it from here: Owlka's tab works on it the normal way. Owlka does it in a "
                    f"new tab {self.owner} can open and watch, and the outcome comes back into this conversation. Reading "
                    "anything, anywhere, and looking things up are fine when the request is about something else.")
        return (f"SYSTEM WORK IS NOT DONE HERE. {what} This chat does not do it: tell {self.person} plainly that it is "
                f"something for {self.owner} to ask for in Owlka. Reading anything, anywhere, and looking things up are fine.")

    def may_hand_off(self) -> bool:
        """The product's say on whether THIS conversation may pass work to the reference app (PrinterPilot: its owner,
        developer mode)."""
        return True

    def hands_off(self) -> bool:
        return self.gate_dir is not None and bool(self.hand_off_cwd) and self.may_hand_off()

    def attachment_path(self, ref: str) -> str | None:
        """One attached file for the reference app's tab, as a path on this Mac. Default: an absolute path to a file
        that exists. A product with upload ids resolves them (PrinterPilot)."""
        p = Path(str(ref or "").strip())
        return str(p) if p.is_absolute() and p.is_file() else None

    def attachment_store(self) -> Any:
        """Where a shown file is kept for the phone: the product's AttachmentStore (``ctx.attachments``, PrinterPilot). A
        product keeping it elsewhere overrides this. None: no show_file."""
        return getattr(self.ctx, "attachments", None)

    def shows_files(self) -> bool:
        return self.attachment_store() is not None and bool(getattr(self.thread, "id", None))

    def show_file_description(self) -> str:
        return (f"SHOW {self.person.upper()} A PICTURE OR FILE in this chat on their phone: a render, a PDF, a sliced-plate "
                "preview, a photo, any file you made or found that they should see. It appears inline; they tap it to open "
                "it full screen and can save, print or share it from there. Use it whenever you want them to see a file: "
                "never ask them to open a path on the Mac, never use `open`, never write a markdown image link (they see "
                "none of those). One call per file. Only files you show leave the Mac.")

    def show_file_note(self) -> str:
        """The system prompt's paragraph on showing files. Empty where this tab cannot show one."""
        if not self.shows_files():
            return ""
        return (f"SHOWING A FILE. {self.person} reads this chat on a phone and cannot see this Mac's screen or files. When "
                "you make or find a picture, PDF, render, sliced-plate preview or any file they should see, call "
                f"mcp__{self.server_name}__{SHOW_FILE} with its full path: it appears in the chat, where they can open it "
                "full screen and save, print or share it. Never tell them to open a path, never use `open`, and never "
                "write a markdown image link: they see none of those. Show only what they asked for or need to see.")

    def asker(self) -> str:
        """Who asked: the latest message's ``who`` (another app records it), else the owner."""
        for turn in reversed(getattr(self.thread, "turns", None) or []):
            if getattr(turn, "role", None) == ROLE_CUSTOMER:
                who = str((getattr(turn, "payload", None) or {}).get("who") or "").strip()
                return who[:40] or self.owner
        return self.owner

    def tools(self) -> list[dict[str, Any]]:
        out = []
        for d in self.reg.describe():
            schema = d["arguments"]
            summary = d["use_when"] + (self.write_note if d.get(self.write_flag) else "")
            if d["name"] == self.ask_tool:
                schema, summary = ASK_SCHEMA, self.ask_description()
            out.append({"name": d["name"], "description": summary, "inputSchema": schema})
        out.append({"name": SUBMIT, "description": f"Give {self.person} your answer. ENDS YOUR TURN. Every finding says "
                    "whether it was measured (with the refs of the measurements it rests on) or inferred.",
                    "inputSchema": SUBMIT_SCHEMA})
        if self.gate_dir is not None:
            out.append({"name": ASK_IN_OWLKA, "description": self.ask_in_owlka_description(),
                        "inputSchema": ASK_IN_OWLKA_SCHEMA})
        if self.shows_files():
            out.append({"name": SHOW_FILE, "description": self.show_file_description(), "inputSchema": SHOW_FILE_SCHEMA})
        if self.hands_off():
            out.append({"name": HAND_TO_OWLKA, "description": self.hand_to_owlka_description(),
                        "inputSchema": HAND_TO_OWLKA_SCHEMA})
        return out

    @staticmethod
    async def _no_stream(request: web.Request) -> web.Response:
        return web.Response(status=405)

    @staticmethod
    async def _end_session(request: web.Request) -> web.Response:
        return web.Response(status=200)

    async def _post(self, request: web.Request) -> web.Response:
        if request.headers.get("Authorization", "") != f"Bearer {self.token}":
            return web.json_response({"error": "unauthorised"}, status=401)
        try:
            msg = await request.json()
        except ValueError:
            return web.json_response({"jsonrpc": "2.0", "id": None,
                                      "error": {"code": -32700, "message": "Parse error"}}, status=400)
        if isinstance(msg, list):
            replies = [r for r in [await self._one(m) for m in msg] if r is not None]
            return web.json_response(replies) if replies else web.Response(status=202)
        reply = await self._one(msg)
        return web.json_response(reply) if reply is not None else web.Response(status=202)

    async def _one(self, m: Any) -> dict[str, Any] | None:
        if not isinstance(m, dict):
            return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid request"}}
        mid, method, params = m.get("id"), m.get("method"), m.get("params") or {}
        if mid is None:
            return None
        if method == "initialize":
            res = {"protocolVersion": params.get("protocolVersion") or PROTOCOL,
                   "capabilities": {"tools": {"listChanged": False}},
                   "serverInfo": {"name": self.server_info_name, "version": "1"}}
        elif method == "ping":
            res = {}
        elif method == "tools/list":
            res = {"tools": self.tools()}
        elif method == "tools/call":
            res = await self.call(str(params.get("name") or ""), params.get("arguments") or {})
        else:
            return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"No method {method}"}}
        return {"jsonrpc": "2.0", "id": mid, "result": res}

    @staticmethod
    def _text(payload: Any, error: bool = False) -> dict[str, Any]:
        text = payload if isinstance(payload, str) else json.dumps(payload, default=str)
        return {"content": [{"type": "text", "text": text}], "isError": error}

    async def call(self, name: str, args: Any) -> dict[str, Any]:
        if self.answer is not None or self.question is not None:
            return self._text("Your turn has already ended. Stop now.", True)
        if name == SUBMIT:
            if not isinstance(args, dict) or not str(args.get("text") or "").strip():
                return self._text("text is required.", True)
            self.answer = {"text": str(args["text"]), "findings": args.get("findings") or []}
            return self._text("Answer recorded. Stop now; do not call anything else.")
        if name == ASK_IN_OWLKA and self.gate_dir is not None:
            return await self._ask_in_owlka(args)
        if name == HAND_TO_OWLKA:
            return await self._hand_to_owlka(args)
        if name == SHOW_FILE and self.shows_files():
            return await self._show_file(args)
        if self.ask_tool is not None and name == self.ask_tool:
            if not isinstance(args, dict) or not str(args.get("question") or "").strip():
                return self._text("question is required.", True)
            self.question = args
            self.job.steps.append({"tool": name, "state": "asked", "note": self.job.note})
            return self._text(f"Question recorded. Stop now; {self.person}'s reply starts the next turn.")
        self.calls += 1
        if self.calls > MAX_TOOL_CALLS:
            return self._text("That is as many tool calls as one turn may make. Submit your answer now with what "
                              "you have.", True)
        return await self.run_tool(name, args)

    async def run_tool(self, name: str, args: Any) -> dict[str, Any]:
        entry = {"tool": name[:64], "state": "running", "note": self.job.note}
        self.job.steps.append(entry)
        res = await self.reg.call(name, args, self.ctx)
        entry["state"] = "done" if res.ok else "refused"
        entry["message"] = res.message[:300]
        if res.proposal:
            entry["needs_the_customer"] = res.proposal
        self.thread.record(res.observations)
        self.thread.say(ROLE_TOOL, res.message, tool=name[:64], payload=res.for_model())
        self.save(self.thread)
        return self._text(res.for_model(), not res.ok)

    async def _ask_in_owlka(self, args: Any) -> dict[str, Any]:
        """The refused step, to the user as an Owlka card. Returns at once: nothing is held open, and nothing is shown in the app
        but the one-line "waiting for the user in Owlka" status."""
        rid = str((args or {}).get("refusal_id") or "") if isinstance(args, dict) else ""
        why = str((args or {}).get("why") or "").strip() if isinstance(args, dict) else ""
        if gate.find_card(self.gate_dir, rid) is None:
            return self._text("There is no refused step with that id in this conversation. Use the refusal_id the "
                              "safety check gave you, exactly.", True)
        if not why:
            return self._text(f"why is required: one plain sentence on why only {self.owner} can decide this.", True)
        owlka = self.owlka or owlka_cards.Owlka()
        how, ref = await asyncio.to_thread(owlka_cards.post_refusal, self.gate_dir, rid, why, owlka)
        if how == "missing":
            return self._text("That refusal has no Owlka card with it (it came from an older safety check). Find another "
                              f"way, or tell {self.person} what you could not do.", True)
        if how == "rejected":
            return self._text(f"Owlka would not take this card, so it did not reach {self.owner}. Do not run the step; "
                              f"tell {self.person} what you could not do.", True)
        if how == "outbox":
            return self._text(f"Owlka could not be reached, so this has not reached {self.owner} yet; {self.product} has "
                              f"kept it and will keep sending it. Stop here and tell {self.person} it is waiting to reach "
                              f"{self.owner} in Owlka.")
        return self._text(f"Sent to {self.owner} in Owlka. Stop here: do not run the step or try it another way. When he "
                          f"answers, {self.product} will tell you; if he approves, run exactly that step again, unchanged.")


    def _chat_line(self, text: str, payload: dict[str, Any]) -> None:
        self.thread.say(ROLE_ASSISTANT, text, payload=payload)
        self.save(self.thread)

    async def _show_file(self, args: Any) -> dict[str, Any]:
        """A file the agent chose to show: copied into the conversation's store and posted as an assistant message with
        it. The phone draws a picture inline and any other file as a tile; tap opens QuickLook, long-press shares."""
        a = args if isinstance(args, dict) else {}
        raw = str(a.get("path") or "").strip()
        if not raw:
            return self._text("path is required: the full path of the file on this Mac.", True)
        p = Path(raw).expanduser()
        if not p.is_absolute():
            return self._text(f"{raw!r} is not a full path. Pass the file's full path (starting with / or ~).", True)
        try:
            p = p.resolve()
        except OSError:
            return self._text(f"There is no file at {raw}.", True)
        if p.is_dir():
            return self._text(f"{p} is a folder. Show the files in it one at a time, or zip it and show the zip.", True)
        if looks_secret(p):
            return self._text(f"{p.name} looks like a key or credentials file, so it is not sent to the phone. If they "
                              "really need it, tell them where it is instead.", True)
        caption = " ".join(str(a.get("caption") or "").split())[:200]
        try:
            shown = await asyncio.to_thread(self.attachment_store().add_shown, str(self.thread.id), p, p.name)
        except OSError as e:
            return self._text(f"{p.name} could not be copied for the phone ({type(e).__name__}).", True)
        except Exception as e:                                   # noqa: BLE001 - the store's AttachmentError, in words
            reason = getattr(e, "reason", None)
            if reason is None:
                raise
            return self._text(f"{reason} {getattr(e, 'fix', '')}".strip(), True)
        is_image = shown["kind"] == "image"
        payload = {"kind": "shown_file", "images": [shown] if is_image else [], "files": [] if is_image else [shown]}
        self._chat_line(caption or shown["name"], payload)
        self.job.steps.append({"tool": SHOW_FILE, "state": "done", "note": getattr(self.job, "note", ""),
                               "message": f"Showed {shown['name']}"})
        what = "picture" if is_image else "file"
        return self._text(f"Shown: {shown['name']} is now in the chat on {self.person}'s phone as a {what} they can open, "
                          "save and share. Refer to it as the one above; do not repeat its path.")

    async def _hand_to_owlka(self, args: Any) -> dict[str, Any]:
        """System work to Owlka: one ``POST /task``. The chat shows "Passing this to Owlka" whatever the model says next;
        the outcome comes back through ``owlka_tasks`` on the Owlka watch."""
        if not self.hands_off():
            return self._text(f"This conversation cannot pass work to Owlka. Tell {self.person} plainly that this needs "
                              f"{self.owner} to ask for it in Owlka.", True)
        a = args if isinstance(args, dict) else {}
        request = str(a.get("request") or "").strip()
        if not request:
            return self._text("request is required: what they asked for, in their words.", True)
        paths: list[str] = []
        for ref in (a.get("attachments") or [])[:12]:
            p = self.attachment_path(str(ref))
            if p is None:
                return self._text(f"The attachment {str(ref)[:60]!r} is not a file on this Mac or an attachment in this "
                                  "conversation. Pass the ids or paths exactly, or leave it out.", True)
            paths.append(p)
        body = owlka_tasks.task_body(request, paths, app=self.product, thread_id=str(self.thread.id),
                                     asker=self.asker(), cwd=self.hand_off_cwd, label=str(a.get("title") or ""))
        owlka = self.owlka or owlka_cards.Owlka()
        how, ref = await asyncio.to_thread(owlka_tasks.hand_to_owlka, self.gate_dir, body, owlka)
        short = owlka_tasks._short(request)                                  # noqa: SLF001
        if how == "paused":
            self._chat_line(f"Owlka is paused (its kill switch is on), so this was not passed to it: {short}",
                            {"kind": "owlka_task", "event": "paused", "task_id": ""})
            return self._text(f"Owlka is paused (its kill switch is on), so this was NOT passed on and nothing started. "
                              f"Tell {self.person} plainly; do not do the work yourself.", True)
        if how == "outbox":
            self._chat_line(f"Passing this to Owlka. Owlka could not be reached just now, so {self.product} will keep "
                            f"sending it; it has not started yet: {short}",
                            {"kind": "owlka_task", "event": "outbox", "task_id": "", "outbox_id": ref})
            return self._text(f"Owlka could not be reached, so this has not started yet; {self.product} has kept it and "
                              "will keep sending it. The chat already says so. Do not do the work yourself.")
        self._chat_line(f"Passing this to Owlka. It is working on it in a new Owlka tab {self.owner} can open, and the "
                        f"outcome will appear here: {short}", {"kind": "owlka_task", "event": "handed", "task_id": ref})
        return self._text(f"Passed to Owlka (task {ref}). It opens a new tab for it and the outcome will be posted into "
                          "this conversation. The chat already says it was passed on: do not repeat that at length, and "
                          "do not do the work yourself.")


class SessionMcp(TurnMcp):
    """The server for the life of a tab's session. Several answers may land in one job (a message folded into a running
    turn): every submit_answer is kept and joined, and the last question wins.

    NO CARD IS HELD HERE. Cards go to the user through Owlka, and the GATE holds the step in
    its hook for his answer; a late answer comes back as a resume turn (``owlka_cards``)."""

    def __init__(self, *a: Any, **kw: Any) -> None:
        super().__init__(*a, **kw)
        self.answers: list[dict[str, Any]] = []
        self.session: Any = None

    def begin(self, job: Any) -> None:
        self.job, self.answer, self.question, self.calls, self.answers = job, None, None, 0, []

    async def call(self, name: str, args: Any) -> dict[str, Any]:
        if name == ASK_IN_OWLKA and self.gate_dir is not None:
            return await self._ask_in_owlka(args)
        if name == HAND_TO_OWLKA:
            return await self._hand_to_owlka(args)
        if self.answer is not None or self.question is not None:
            return self._text("Your turn has already ended. Stop now.", True)
        if name == SUBMIT:
            if not isinstance(args, dict) or not str(args.get("text") or "").strip():
                return self._text("text is required.", True)
            self.answers.append({"text": str(args["text"]), "findings": args.get("findings") or []})
            return self._text("Answer recorded. If nothing else is waiting, stop now.")
        self.calls = 0                            # a reference app tab has no per-turn tool cap
        return await super().call(name, args)

    def combined(self) -> dict[str, Any] | None:
        parts = [a for a in self.answers if a["text"].strip()]
        if self.answer is not None:
            parts.append(self.answer)
        if not parts:
            return None
        return {"text": "\n\n".join(p["text"] for p in parts),
                "findings": [f for p in parts for f in (p.get("findings") or [])]}
