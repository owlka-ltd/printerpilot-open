"""A THROWAWAY stand-in for Owlka's local card server, for the unit tests and the e2e harness. Never the real one.

The routes and answers the gate and ``claude_tab.owlka_cards`` use, in the desktop app's shapes
(``src-tauri/src/rpc_engine/ask_store/server.rs``):

  POST /ask                  -> {ok, ask_id, created, pushed, push_deferred}; a blocking card for a step already pending
                                in the same conversation is folded onto it (created: false), as Owlka's DEDUP-1 does.
  GET  /ask/<id>             -> {ok, ask: <envelope>, gate_key} with `state`, `options`, `answered`; 404 when unknown.
  POST /ask/claim-approval   -> {ok, verdict: approved|denied|pending|none, ask_id}: the newest answered card for
                                (conversation_id, gate_key); an approval is spent by the first claim (one-shot).
  GET  /asks/pending         -> {asks: [...]}
  POST /task                 -> 202 {ok, task_id, created, state}; the same (app, thread, request_id) again is 200 with
                                created: false and opens nothing, as the desktop app's `task_intake.rs` does; 503 {paused}
                                while `paused` is set (Owlka's kill switch).
  GET  /task/<id>            -> {ok, task: {..., state, reports: [...]}}; 404 when unknown.
  every route but /health needs the X-Owlka-Ask-Token header.

Plus one route the real one does not have, ``POST /ask/<id>/answer {"approve": bool}``: the test standing in for the user's tap. And
``report(task_id, outcome, text)``: the test standing in for the Owlka tab writing its report file. Its own sqlite in the caller's
folder and a random port; ``assert`` refuses Owlka's real port and store.
"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

LIVE_ASK_PORT = 8097
LIVE_ASK_DB = Path.home() / ".claude" / "asks-rust.sqlite3"


class FakeOwlka:
    def __init__(self, folder: Path, token: str | None = None) -> None:
        self.db_path = Path(folder) / "asks-fake.sqlite3"
        assert os.path.realpath(self.db_path) != os.path.realpath(LIVE_ASK_DB)
        self.token = token or uuid.uuid4().hex
        self.down = False                                   # True: every route answers 503, as a closed Owlka would not
        self._lock = threading.Lock()
        self._db = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._db.execute("CREATE TABLE IF NOT EXISTS asks(ask_id TEXT PRIMARY KEY, created_ts REAL, body TEXT, "
                         "state TEXT, answered_option INTEGER, answered_ts REAL, consumed_ts REAL, "
                         "conversation_id TEXT, gate_key TEXT)")
        self._db.commit()
        self.posts: list[dict[str, Any]] = []
        self.claims: list[dict[str, Any]] = []
        self.paused = False                                 # True: POST /task answers 503 paused, as Owlka's kill switch does
        self.lose_next_task_reply = False                   # True once: POST /task is TAKEN but the reply is lost (a 503)
        self.task_posts: list[dict[str, Any]] = []          # every POST /task body, in order
        self.tasks: dict[str, dict[str, Any]] = {}          # task_id -> the record, with "reports"
        store = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a: Any) -> None:
                return

            def _send(self, code: int, payload: dict) -> None:
                raw = json.dumps(payload).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def _ok(self) -> bool:
                if store.down:
                    self._send(503, {"ok": False, "error": "down"})
                    return False
                if self.path == "/health":
                    return True
                if self.headers.get("X-Owlka-Ask-Token") != store.token:
                    self._send(401, {"ok": False, "error": "token"})
                    return False
                return True

            def _body(self) -> dict:
                n = int(self.headers.get("Content-Length") or 0)
                try:
                    return json.loads(self.rfile.read(n) or b"{}")
                except ValueError:
                    return {}

            def do_GET(self) -> None:
                if not self._ok():
                    return
                if self.path == "/health":
                    return self._send(200, {"ok": True})
                if self.path.startswith("/task/"):
                    t = store.tasks.get(self.path[len("/task/"):])
                    return self._send(200, {"ok": True, "task": t}) if t else \
                        self._send(404, {"ok": False, "error": "no such task"})
                if self.path.startswith("/asks/pending"):
                    return self._send(200, {"asks": [store.envelope(a) for a in store.ids("pending")]})
                if self.path.startswith("/ask/"):
                    env = store.envelope(self.path[len("/ask/"):])
                    return self._send(200, {"ok": True, "ask": env, "gate_key": env["gate_key"]}) if env else \
                        self._send(404, {"ok": False, "error": "not found"})
                self._send(404, {"ok": False})

            def do_POST(self) -> None:
                if not self._ok():
                    return
                body = self._body()
                if self.path == "/ask":
                    return self._send(*store.post(body))
                if self.path == "/task":
                    code, payload = store.post_task(body)
                    if store.lose_next_task_reply:
                        store.lose_next_task_reply = False
                        return self._send(503, {"ok": False, "error": "reply lost"})
                    return self._send(code, payload)
                if self.path == "/ask/claim-approval":
                    return self._send(200, store.claim(body))
                if self.path.startswith("/ask/") and self.path.endswith("/answer"):
                    ok = store.answer(self.path[len("/ask/"):-len("/answer")], bool(body.get("approve")))
                    return self._send(200 if ok else 409, {"ok": ok})
                self._send(404, {"ok": False})

        self._srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.port = self._srv.server_address[1]
        assert self.port != LIVE_ASK_PORT
        self.url = f"http://127.0.0.1:{self.port}"
        self._thread = threading.Thread(target=self._srv.serve_forever, daemon=True)
        self._thread.start()

    # ---- the store
    def post(self, body: dict) -> tuple[int, dict]:
        self.posts.append(body)
        gk, conv = str(body.get("gate_key") or ""), str(body.get("conversation_id") or "")
        if not gk:
            return 400, {"ok": False, "error": "gate_key required"}
        if body.get("source", "hook") not in ("hook", "native_fallback", "code_review"):
            return 400, {"ok": False, "error": "bad source"}
        with self._lock:
            row = self._db.execute("SELECT ask_id FROM asks WHERE state='pending' AND gate_key=? AND conversation_id=?",
                                   (gk, conv)).fetchone()
            if row:
                return 200, {"ok": True, "ask_id": row[0], "created": False, "pushed": False, "push_deferred": False}
            aid = "ask-" + uuid.uuid4().hex[:16]
            self._db.execute("INSERT INTO asks VALUES(?,?,?,'pending',NULL,NULL,NULL,?,?)",
                             (aid, time.time(), json.dumps(body), conv, gk))
            self._db.commit()
        return 200, {"ok": True, "ask_id": aid, "created": True, "pushed": False, "push_deferred": True}

    def post_task(self, body: dict) -> tuple[int, dict]:
        self.task_posts.append(body)
        if self.paused:
            return 503, {"ok": False, "paused": True, "error": "Owlka is paused"}
        o = body.get("origin") if isinstance(body.get("origin"), dict) else {}
        if not str(body.get("prompt") or "").strip() or not all(str(o.get(k) or "").strip()
                                                                for k in ("app", "thread_id", "asker")):
            return 400, {"ok": False, "error": "prompt and origin {app, thread_id, asker} are required"}
        rid = str(o.get("request_id") or "") or uuid.uuid4().hex
        tid = "task-" + uuid.uuid5(uuid.NAMESPACE_URL, f"{o['app']}\0{o['thread_id']}\0{rid}").hex[:24]
        with self._lock:
            if tid in self.tasks:
                return 200, {"ok": True, "task_id": tid, "created": False, "state": self.tasks[tid]["state"]}
            self.tasks[tid] = {"id": tid, "created": time.time(), "state": "briefed", "label": body.get("label"),
                               "cwd": body.get("cwd"), "origin": dict(o), "prompt": body.get("prompt"), "reports": []}
        return 202, {"ok": True, "task_id": tid, "created": True, "state": "opening"}

    def report(self, task_id: str, outcome: str, text: str) -> None:
        with self._lock:
            reps = self.tasks[task_id]["reports"]
            reps.append({"id": f"{len(reps) + 1:015d}-fake", "outcome": outcome, "text": text, "at": time.time()})

    def set_task_state(self, task_id: str, state: str, error: str = "") -> None:
        with self._lock:
            self.tasks[task_id].update(state=state, **({"error": error} if error else {}))

    def ids(self, state: str | None = None) -> list[str]:
        with self._lock:
            q = "SELECT ask_id FROM asks" + (" WHERE state=?" if state else "") + " ORDER BY created_ts"
            return [r[0] for r in self._db.execute(q, (state,) if state else ())]

    def envelope(self, aid: str) -> dict | None:
        with self._lock:
            r = self._db.execute("SELECT ask_id, created_ts, body, state, answered_option, answered_ts, consumed_ts, "
                                 "gate_key FROM asks WHERE ask_id=?", (aid,)).fetchone()
        if r is None:
            return None
        body = json.loads(r[2])
        return {"ask_id": r[0], "created_ts": r[1], "state": r[3], "blocking": True, "gate_key": r[7],
                "options": body.get("options") or [], "fields": body, "consumed": r[6] is not None,
                "context": {"headline": body.get("headline", "")},
                "answered": {"option": r[4], "by": "fake", "ts": r[5]} if r[4] is not None else None,
                **({"resolved": True} if r[3] != "pending" else {})}

    def answer(self, aid: str, approve: bool) -> bool:
        with self._lock:
            cur = self._db.execute("UPDATE asks SET state='answered', answered_option=?, answered_ts=? "
                                   "WHERE ask_id=? AND state='pending'", (1 if approve else 2, time.time(), aid))
            self._db.commit()
            return cur.rowcount == 1

    def claim(self, body: dict) -> dict:
        self.claims.append(body)
        gk, conv = str(body.get("gate_key") or ""), str(body.get("conversation_id") or "")
        with self._lock:
            r = self._db.execute("SELECT ask_id, state, answered_option, consumed_ts FROM asks WHERE gate_key=? AND "
                                 "conversation_id=? ORDER BY created_ts DESC LIMIT 1", (gk, conv)).fetchone()
            if r is None:
                return {"ok": True, "verdict": "none"}
            aid, state, opt, consumed = r
            if state == "pending":
                return {"ok": True, "verdict": "pending", "ask_id": aid}
            if opt == 2:
                return {"ok": True, "verdict": "denied", "ask_id": aid}
            if opt == 1 and consumed is None:
                self._db.execute("UPDATE asks SET consumed_ts=? WHERE ask_id=?", (time.time(), aid))
                self._db.commit()
                return {"ok": True, "verdict": "approved", "ask_id": aid}
            return {"ok": True, "verdict": "none"}

    def consumed(self, aid: str) -> bool:
        with self._lock:
            r = self._db.execute("SELECT consumed_ts FROM asks WHERE ask_id=?", (aid,)).fetchone()
        return bool(r and r[0] is not None)

    def close(self) -> None:
        self._srv.shutdown()
        self._srv.server_close()
        self._db.close()
