"""A stand-in for Owlka's local card server, so a chat's hand-over to Owlka can move through its stages in the workshop.

The hub's Owlka watch (`claude_tab.owlka_tasks.round_for`, unmodified, every 15 s) reads `GET /task/<id>` for every task a
conversation handed to Owlka and turns what it finds into the job card's stages: a tab open is "Picked up", a report is
"Working", a `done` report is "Done". This answers those reads from a small table a sweep script changes through the
workshop's control port (`POST /__owlka/task`, see `madeup_workshop.py`). `POST /task` and `POST /ask` are answered too, so a
"Send again" re-post is taken (Owlka dedupes on the request id, and so does this).

Loopback only, a token header like Owlka's own (`OWLKA_ASK_TOKEN`, set in the workshop hub's environment). Nothing here
reaches the real Owlka.
"""
from __future__ import annotations

import json
import time
from typing import Any

TOKEN = "made-up-owlka-token"
TOKEN_HEADER = "X-Owlka-Ask-Token"
#: The task the workshop's seeded conversation handed to Owlka (`seed.py`, `seed_chat_extras`).
SEEDED_TASK = "task-madeup-1"


class FakeOwlka:
    def __init__(self, log_path=None) -> None:
        self.log_path = log_path
        self.reset()

    def reset(self) -> None:
        # task id -> {"state": ..., "reports": [...]}; a seeded hand-over starts with Owlka having opened no tab yet.
        self.tasks: dict[str, dict[str, Any]] = {SEEDED_TASK: {"state": "queued", "reports": []}}
        self.posted: list[dict[str, Any]] = []

    def _log(self, what: dict[str, Any]) -> None:
        if self.log_path:
            with open(self.log_path, "a", encoding="utf-8") as f:
                f.write(json.dumps({"ts": time.time(), **what}) + "\n")

    def set_task(self, task_id: str, state: str | None, report: dict[str, Any] | None) -> dict[str, Any]:
        t = self.tasks.setdefault(task_id, {"state": "queued", "reports": []})
        if state:
            t["state"] = state
        if report:
            t["reports"].append({"id": report.get("id") or f"r{len(t['reports']) + 1}", "outcome": report.get("outcome", "progress"),
                                 "text": report.get("text", "")})
        return t

    def app(self):
        from aiohttp import web

        def ok(req) -> bool:
            return req.headers.get(TOKEN_HEADER) == TOKEN

        async def get_task(req):
            if not ok(req):
                return web.json_response({"error": "bad token"}, status=401)
            tid = req.match_info["tid"]
            self._log({"get": tid})
            t = self.tasks.get(tid)
            if t is None:
                return web.json_response({"error": "no such task"}, status=404)
            return web.json_response({"task": {"id": tid, **t}})

        async def post_task(req):
            if not ok(req):
                return web.json_response({"error": "bad token"}, status=401)
            body = await req.json()
            self.posted.append(body)
            self._log({"post_task": (body.get("origin") or {}).get("request_id")})
            rid = str((body.get("origin") or {}).get("request_id") or "")
            tid = SEEDED_TASK if rid == "h-madeup-1" else f"task-madeup-{len(self.tasks) + 1}"
            self.tasks.setdefault(tid, {"state": "queued", "reports": []})
            return web.json_response({"ok": True, "task_id": tid, "created": time.time()})

        async def post_ask(req):
            if not ok(req):
                return web.json_response({"error": "bad token"}, status=401)
            return web.json_response({"ok": True, "ask_id": f"ask-madeup-{int(time.time())}", "created": time.time()})

        async def get_ask(req):
            return web.json_response({"error": "no such ask"}, status=404)

        a = web.Application()
        a.router.add_get("/task/{tid}", get_task)
        a.router.add_post("/task", post_task)
        a.router.add_post("/ask", post_ask)
        a.router.add_get("/ask/{aid}", get_ask)
        return a
