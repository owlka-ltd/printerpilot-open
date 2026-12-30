"""THE CHAT'S WAY INTO THE CUSTOMER'S OWN SITE SESSION: a hand-over queue between the hub and a connected PrinterPilot app.

Why it exists. MakerWorld gives its files only to a signed-in browser. The hub has no such session, so `SitesService.add` raises
`FetchViaClient` and a SCREEN in the app makes that one request in its own signed-in web view. The chat assistant has no screen, so
before this module its `add_model_to_library` could only tell the user to go and do it himself.

How it works. The Mac app keeps one long-poll open (`GET /v1/sites/client-fetch/next`). When the chat needs a signed
request, it puts the hub's own `fetch_via_client` instruction here and waits. The app takes it, makes that ONE request in
the customer's own session (the same hidden page and the same origin/path checks its Download button uses,
`site_session.rs`), and posts the raw answer back (`POST /v1/sites/client-fetch/{id}`). The chat tool then reads the signed
link out of it and the hub downloads the file through its usual host allowlist.

What it never does: see or store a password, answer or retry a bot check (a 401/403 or a page that is not data comes back
as "sign in" in words), or let an app run anything but the instruction the hub wrote. It holds nothing on disk; a hub
restart drops what is waiting, and the chat says so.

THREAT MODEL: accidents (no app open, an app that went away mid-request, a stale job). Every caller is already a paired
client of this hub; this is not a defence against a hostile paired app.
"""
from __future__ import annotations

import asyncio
import itertools
import time
from dataclasses import dataclass, field
from typing import Any, Callable

#: An app counts as reachable if it asked for work this recently. Its long-poll is 25 s, so 60 s allows one missed beat.
PRESENT_S = 60.0
#: How long the chat waits for an app to answer one request (the app's own page load + request ceiling is 75 s).
ANSWER_S = 100.0
#: The longest one long-poll is held open.
MAX_POLL_S = 30.0


class NoClient(Exception):
    """No signed-in app has asked for work recently, so nobody would pick the request up."""


class NoAnswer(Exception):
    """An app took the request but never answered in time."""


@dataclass
class _Job:
    id: str
    call: dict[str, Any]
    created: float
    future: asyncio.Future[dict[str, Any]]
    taken: bool = False
    sites: frozenset[str] = field(default_factory=frozenset)


class ClientFetchBroker:
    def __init__(self, clock: Callable[[], float] = time.monotonic, present_s: float = PRESENT_S):
        self.clock, self.present_s = clock, present_s
        self._jobs: dict[str, _Job] = {}
        self._ids = itertools.count(1)
        self._wake = asyncio.Event()
        self._seen: dict[str, float] = {}           # site -> last time an app able to fetch for it asked for work

    # ---- the app's side -----------------------------------------------------------------------------------------------
    def _note_poll(self, sites: frozenset[str]) -> None:
        now = self.clock()
        for s in sites:
            self._seen[s] = now

    def _take(self, sites: frozenset[str]) -> dict[str, Any] | None:
        for j in self._jobs.values():
            if not j.taken and not j.future.done() and j.call.get("site") in sites:
                j.taken = True
                return {"id": j.id, "fetch_via_client": j.call}
        return None

    async def next(self, sites: frozenset[str], wait: float) -> dict[str, Any] | None:
        """One long-poll from an app that can make signed requests for `sites`: the next waiting job, or None after `wait`."""
        wait = max(0.0, min(wait, MAX_POLL_S))
        deadline = self.clock() + wait
        while True:
            self._note_poll(sites)
            self._wake.clear()              # cleared BEFORE looking, so a job added after the look still wakes this poll
            job = self._take(sites)
            if job is not None:
                return job
            left = deadline - self.clock()
            if left <= 0:
                return None
            try:
                await asyncio.wait_for(self._wake.wait(), timeout=min(left, 5.0))
            except asyncio.TimeoutError:
                pass

    def answer(self, job_id: str, answer: dict[str, Any]) -> bool:
        """The app's answer to one job. False when there is no such job (finished, timed out, or from before a restart)."""
        j = self._jobs.get(job_id)
        if j is None or j.future.done():
            return False
        j.future.set_result(answer)
        return True

    # ---- the hub's side -----------------------------------------------------------------------------------------------
    def reachable(self, site: str) -> bool:
        seen = self._seen.get(site)
        return seen is not None and self.clock() - seen <= self.present_s

    async def request(self, call: dict[str, Any], timeout: float = ANSWER_S) -> dict[str, Any]:
        """Hand `call` (a `fetch_via_client` instruction) to a connected app and wait for its raw answer
        (`{status, type, text}` or `{error}`). Raises NoClient when no app is there to take it, NoAnswer when none answered."""
        site = str(call.get("site") or "")
        if not self.reachable(site):
            raise NoClient(site)
        jid = f"cf{next(self._ids)}-{int(time.time())}"
        fut: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        self._jobs[jid] = _Job(jid, dict(call), self.clock(), fut)
        self._wake.set()
        try:
            return await asyncio.wait_for(asyncio.shield(fut), timeout=timeout)
        except asyncio.TimeoutError as e:
            raise NoAnswer(site) from e
        finally:
            self._jobs.pop(jid, None)
