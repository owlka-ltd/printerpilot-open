"""The relay door into the hub's v1 API (docs/SPEC-TRANSPORT.md section 5).

There is ONE API and two ways in. This module never routes: it builds an in-process aiohttp request and
hands it to the SAME `web.Application` the HTTP server runs, so the route table, every handler, every
error body and the executor's safety rules are the ones HTTP gets. The only thing it changes is who
vouches for the caller: `server.RELAY_PEER` tells `auth_mw` that the paired phone's key already did.

Uses `app._handle`, aiohttp's own request entry point, because the public alternative is a loopback HTTP
call that would need a credential or an unauthenticated socket. aiohttp is pinned in requirements.txt and
test_tunnel.py::test_the_seam_still_reaches_the_real_route_table fails loudly if an upgrade moves it."""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import time
from collections import OrderedDict
from typing import Any

from aiohttp import web
from aiohttp.base_protocol import BaseProtocol
from aiohttp.streams import StreamReader
from aiohttp.test_utils import make_mocked_request
from yarl import URL

from .server import RELAY_PEER

log = logging.getLogger("printerpilot.relay.tunnel")

METHODS = {"GET", "POST", "PATCH", "PUT", "DELETE"}
SAFE_METHODS = {"GET"}            # re-run on a repeated id; everything else is answered once per id
DEDUP_WINDOW_S = 10 * 60
DEDUP_MAX = 512
# TWO CLOCKS ON ONE REQUEST, AND THE SHORTER ONE WAS INVISIBLE TO THE SIDE THAT SET THE LONGER ONE. That was
# the bug, found from the user's about the Make screen.
#
# This was 55 s, and it cuts off EVERY relayed call -- the phone's own ceiling never reaches the decision.
# `POST /v1/ask/design` is not `not_tunnelled`, so "describe it and let the AI build it" came back 504 "The
# hub took too long to answer" after 55 s. Generation was MEASURED at 19.3, 21.0, 48.3 and 68.9 seconds
# (`HubClient.swift`, `AskTimeouts`), so the slowest ordinary brief already failed over the relay, and the
# relay is the customer's route whenever they are not on their own network.
#
# Nobody saw it because everyone looked OUTWARD. `RelayHubClient.askDesignOptions` says what was checked:
# the relay service and the NGINX in front of it (3,600 s, measured). Both
# are fine. The cap was in the hub's own front door, in this repo, three directories from the constant that
# was being raised to fix it.
#
# SO THE APP'S NUMBER NOW DECIDES, which is what it was written to be. This is a BACKSTOP against a handler
# that never returns, not a policy about how long work may take: the phone carries its own per-request
# timeout on every call (15 s for an ordinary GET, up to `AskTimeouts.design` for a generation), and that is
# the clock the customer actually experiences. A second, shorter, hub-side clock can only ever overrule the
# first one wrongly.
#
# It is deliberately ONE number and not a per-route table. A table here would be a hand-kept mirror of the
# Swift ceilings with nothing to keep it in step -- the drift this codebase keeps paying for -- and the cost
# of being generous is one lingering asyncio task per wedged handler, which the 10-minute dedup window and
# the phone's own timeout already bound.
APP_LONGEST_WAIT_S = 2400.0       # `AskTimeouts.design` in PrinterPilot/Hub/HubClient.swift
CALL_TIMEOUT_S = APP_LONGEST_WAIT_S
MAX_ID_LEN = 64                   # the relay caps `mid` at 64; an id is a 26-char ULID


def _err(status: int, reason: str, fix: str = "") -> tuple[int, dict]:
    return status, {"reason": reason, "fix": fix}


def _body_of(resp: web.StreamResponse) -> tuple[int, Any]:
    """The HTTP response as (status, JSON body). JSON stays JSON; anything else (a JPEG) is wrapped, since
    an envelope body is JSON."""
    raw = getattr(resp, "body", None)
    if isinstance(raw, str):
        raw = raw.encode()
    if not isinstance(raw, (bytes, bytearray)):
        return _err(502, "The hub produced a response that cannot be sent through the relay.", "Try again.")
    ctype = getattr(resp, "content_type", "") or ""
    if ctype == "application/json":
        if not raw:
            return resp.status, None
        try:
            return resp.status, json.loads(raw)
        except ValueError:
            return _err(502, "The hub produced an unreadable response.", "Try again.")
    if resp.status >= 400:           # aiohttp's own plain-text 404 / 405: give it the hub's error shape
        return _err(resp.status, raw.decode("utf-8", "replace") or "The request failed.")
    out = {"content_type": ctype, "data_b64": base64.b64encode(bytes(raw)).decode("ascii")}
    # Which kind of picture this is (embedded / camera / ...), so a client behind the relay can label a camera frame as
    # "how it looked" exactly as one on the home network does. Absent for every other kind of body.
    src = resp.headers.get("X-Picture-Source")
    if src:
        out["picture_source"] = src
    return resp.status, out


async def call_route(app: web.Application, peer: str, method: str, path: str, query: dict | None,
                     body: Any) -> tuple[int, Any]:
    """Run one request through the app's real route table and middleware. Returns (status, JSON body)."""
    url = URL(path)
    if not path.startswith("/") or path.startswith("//") or url.query_string or url.fragment:
        return _err(400, "The request path is not valid.")
    if query:
        url = url.with_query({str(k): str(v) for k, v in query.items()})
    loop = asyncio.get_running_loop()
    raw = json.dumps(body).encode() if body is not None else b""
    # The whole body is already in memory, and there is no parser or socket behind this reader to pause: a limit below the
    # body's size makes aiohttp 3.14 try to pause one (AssertionError).
    payload = StreamReader(BaseProtocol(loop), max(2 ** 16, len(raw)), loop=loop)
    headers = {}
    if body is not None:
        payload.feed_data(raw)
        headers = {"Content-Type": "application/json", "Content-Length": str(len(raw))}
    payload.feed_eof()
    request = make_mocked_request(method, str(url), headers=headers, app=app, payload=payload)
    request[RELAY_PEER] = peer

    match = await app.router.resolve(request)
    if getattr(match.handler, "not_tunnelled", False):
        return _err(501, "This call streams and cannot go through the relay.",
                    "Status arrives as pushed updates instead.")
    try:
        resp = await asyncio.wait_for(app._handle(request), CALL_TIMEOUT_S)
    except web.HTTPException as e:       # aiohttp's own 404 / 405 are raised, not returned
        resp = e
    except asyncio.TimeoutError:
        return _err(504, "The hub took too long to answer.", "Try again.")
    except Exception:
        log.exception("relay request %s %s failed inside the hub", method, path)
        return _err(500, "The hub hit an unexpected error.", "Try again; if it keeps happening, restart the hub.")
    return _body_of(resp)


class Tunnel:
    """Turns a `req` frame into a `res` frame, answering a repeated non-GET id with the original answer."""

    def __init__(self, app: web.Application, clock=time.monotonic):
        self._app, self._clock = app, clock
        # (peer, id) -> (fingerprint, started_at, Task producing (status, body))
        self._seen: OrderedDict[tuple[str, str], tuple[tuple, float, asyncio.Task]] = OrderedDict()

    def _evict(self) -> None:
        now = self._clock()
        while self._seen:
            key, (_, at, task) = next(iter(self._seen.items()))
            if task.done() and (now - at > DEDUP_WINDOW_S or len(self._seen) > DEDUP_MAX):
                del self._seen[key]
            else:
                break

    def _forget_if_failed(self, key: tuple[str, str], task: asyncio.Task) -> None:
        """Duplicate suppression stops an action happening twice. A 5xx (timeout, crash) means it did not
        happen, so a retry under the same id must get a fresh attempt, not the stale failure. Callers
        already waiting on this attempt still receive its result."""
        if task.cancelled() or task.exception() is not None or task.result()[0] >= 500:
            entry = self._seen.get(key)
            if entry is not None and entry[2] is task:
                del self._seen[key]

    async def handle(self, peer: str, req: dict) -> dict | None:
        """The `res` frame for `req`, or None when there is no usable id to answer under (logged)."""
        rid = req.get("id")
        if not isinstance(rid, str) or not rid or len(rid) > MAX_ID_LEN:
            log.warning("dropping a req frame from %s... with no usable id", peer[:8])
            return None
        method, path, query, body = req.get("method"), req.get("path"), req.get("query"), req.get("body")
        if method not in METHODS or not isinstance(path, str) or not (query is None or isinstance(query, dict)):
            status, out = _err(400, "The request was not valid.", "Update the app and try again.")
            return {"k": "res", "id": rid, "status": status, "body": out}

        if method in SAFE_METHODS:
            status, out = await call_route(self._app, peer, method, path, query, body)
            return {"k": "res", "id": rid, "status": status, "body": out}

        self._evict()
        fingerprint = (method, path, json.dumps(query, sort_keys=True), json.dumps(body, sort_keys=True))
        key = (peer, rid)
        hit = self._seen.get(key)
        if hit is not None:
            if hit[0] != fingerprint:
                status, out = _err(409, "That request id was already used for a different request.",
                                   "Send it again as a new request.")
                return {"k": "res", "id": rid, "status": status, "body": out}
            log.info("repeated request id %s from %s...: answering the first call, not running it again",
                     rid, peer[:8])
            status, out = await asyncio.shield(hit[2])
            return {"k": "res", "id": rid, "status": status, "body": out}
        task = asyncio.ensure_future(call_route(self._app, peer, method, path, query, body))
        self._seen[key] = (fingerprint, self._clock(), task)
        task.add_done_callback(lambda t: self._forget_if_failed(key, t))
        status, out = await asyncio.shield(task)
        return {"k": "res", "id": rid, "status": status, "body": out}
