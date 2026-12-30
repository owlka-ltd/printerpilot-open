"""Searching and reading the model sites LIVE, as a well-behaved visitor. AI search and in-app browsing both stand on this.

There is no index and no crawler: the sites' own search already covers everything and is never stale, so each search asks for one page
of results from one site, the listing only.

THE POLITENESS RULES, each pinned by a test:
  * robots.txt is read before the first request of a day, per site, and a site whose robots.txt cannot be read, or now disallows
    what we call, is NOT asked (404/410 is "no rules", RFC 9309). Re-read every 24 h, never assumed static. The one exception is a
    published API the site has issued a key for (`sites/service.py`, ROBOTS_EXEMPT_KEYED_API).
  * ONE request at a time per site, never closer together than `delay` seconds (default 3, never below 1).
  * An honest User-Agent (`USER_AGENT`). MakerWorld is reached through the person's OWN browser, with its own User-Agent; nothing is
    forged.
  * A 429 or 5xx backs the site off 15 min, doubling to 24 h, honouring Retry-After as a floor. A 403, or a 200 that is not the
    API's (a bot check), waits 24 h and is recorded as needing a PERSON. We never solve or evade a check. All of it is persisted on
    disk, so a hub restart does not forget and try again.
  * A daily request cap per site. A search that would exceed it is refused with a sentence.

TWO WAYS IN. Printables has a GraphQL endpoint that answers a plain request. MakerWorld sits behind a bot check and is reached by asking
a Chrome the person has cleared (DevTools on 127.0.0.1:9222), through the `PageFetcher` seam in `makerworld.py`. With NO such Chrome,
MakerWorld is not searched and the search says so in a sentence; the others still are. (Browsing MakerWorld in an app needs no such
Chrome: the app asks in the person's own web view, see `FetchViaClient`.)

THREAT MODEL: accidents (a site that changes shape, a browser that is gone, a runaway loop), not a hostile site.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import json
import os
import time
from pathlib import Path
from typing import Any, Awaitable, Callable
from urllib.parse import quote

from . import makerworld, printables
from .base import IndexItem
from .makerworld import robots_allows  # noqa: F401  (re-exported)

USER_AGENT = printables.USER_AGENT
DEFAULT_DELAY = 3.0
MIN_DELAY = 1.0
DAILY_CAP = 300                                    # live requests per site per UTC day, robots.txt fetches included
ROBOTS_TTL_S = 86400.0
BACKOFF_STEPS_S = (900.0, 1800.0, 3600.0, 7200.0, 14400.0, 28800.0, 86400.0)
CHALLENGE_BACKOFF_S = 86400.0
SHAPE_BACKOFF_S = 21600.0
ROBOTS_BACKOFF_S = 3600.0                         # a robots.txt that disallows or cannot be read: do not re-fetch it on every search
BROWSER_ENDPOINT = "http://127.0.0.1:9222"
PRINTABLES_PAGE = printables.PAGE_SIZE
MAKERWORLD_PAGE = makerworld.PAGE_SIZE
SITE_NAMES = {"printables": "Printables", "makerworld": "MakerWorld", "thingiverse": "Thingiverse", "myminifactory": "MyMiniFactory"}


class SiteStopped(Exception):
    """A site cannot be searched right now. ``reason`` is one plain sentence for the customer; ``kind`` is for code:
    rate | challenge | outage | shape | robots | cap | absent | browser."""

    def __init__(self, reason: str, kind: str):
        super().__init__(reason)
        self.reason, self.kind = reason, kind


class BrowserTrouble(Exception):
    """The person's Chrome is gone or silent. Not the site's fault, so it is never recorded as a backoff against the site."""


class Courtesy:
    """Pacing, the daily cap, robots bookkeeping and persisted backoff, shared by every live request to a site."""

    def __init__(self, state_path: Path, *, delay: float = DEFAULT_DELAY, daily_cap: int = DAILY_CAP,
                 clock: Callable[[], float] = time.time, sleep: Callable[[float], Awaitable[None]] = asyncio.sleep):
        self.path = Path(state_path)
        self.delay = max(float(delay), MIN_DELAY)
        self.daily_cap = daily_cap
        self.clock, self.sleep = clock, sleep
        self._locks: dict[str, asyncio.Lock] = {}
        self._next_ok: dict[str, float] = {}
        self.requests: dict[str, int] = {}          # requests made by THIS object, per site: what a report quotes

    # ---- persisted state ---------------------------------------------------------------------------------------
    def _load(self) -> dict[str, Any]:
        try:
            d = json.loads(self.path.read_text())
            return d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save(self, d: dict[str, Any]) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(d))
            os.replace(tmp, self.path)
        except OSError:
            pass                                      # losing a note about a backoff must not break a search

    def site_state(self, site: str) -> dict[str, Any]:
        return dict(self._load().get(site) or {})

    def _put(self, site: str, **kv: Any) -> None:
        d = self._load()
        d.setdefault(site, {}).update(kv)
        self._save(d)

    def _day(self) -> str:
        return dt.datetime.fromtimestamp(self.clock(), dt.timezone.utc).strftime("%Y-%m-%d")

    def spent_today(self, site: str) -> int:
        rec = self.site_state(site).get("requests") or {}
        return int(rec.get("n", 0)) if rec.get("day") == self._day() else 0

    def stand_down(self, site: str) -> SiteStopped | None:
        """Why this site must not be asked right now, or None."""
        st = self.site_state(site)
        until = float(st.get("backoff_until", 0) or 0)
        name = SITE_NAMES.get(site, site)
        if until > self.clock():
            if st.get("needs_a_person"):
                return SiteStopped(f"{name} is showing a check that a person has to clear, so it is not being searched.", "challenge")
            if st.get("backoff_kind") == "robots":
                return SiteStopped(str(st.get("backoff_reason")), "robots")
            return SiteStopped(f"{name} asked to be left alone for a while ({st.get('backoff_reason', 'rate limit')}), so it is not being searched.",
                               str(st.get("backoff_kind") or "rate"))
        if self.spent_today(site) >= self.daily_cap:
            return SiteStopped(f"PrinterPilot has already made {self.daily_cap} requests to {name} today, so it stops there.", "cap")
        return None

    def _back_off(self, site: str, kind: str, retry_after: float | None, sentence: str) -> None:
        st = self.site_state(site)
        streak = int(st.get("fail_streak", 0)) + 1
        if kind == "challenge":
            secs = CHALLENGE_BACKOFF_S
        elif kind == "shape":
            secs = SHAPE_BACKOFF_S
        elif kind == "robots":
            secs = ROBOTS_BACKOFF_S
        else:
            secs = BACKOFF_STEPS_S[min(streak - 1, len(BACKOFF_STEPS_S) - 1)]
        if retry_after:
            secs = max(secs, min(retry_after, 86400.0))      # the site's own Retry-After is a floor, never ignored
        self._put(site, fail_streak=streak, backoff_until=self.clock() + secs, backoff_reason=sentence, backoff_kind=kind,
                  needs_a_person=(kind == "challenge"))

    # ---- one request -------------------------------------------------------------------------------------------
    async def request(self, site: str, call: Callable[[], Awaitable[tuple[int, Any, float | None]]], *, text: bool = False) -> tuple[int, Any]:
        """Pace, count, make ONE request, and turn anything but a clean answer into a recorded `SiteStopped`.
        ``call`` returns (status, payload, retry_after). ``text`` is for robots.txt, where 404/410 is a clean answer."""
        import aiohttp
        name = SITE_NAMES.get(site, site)
        lock = self._locks.setdefault(site, asyncio.Lock())
        async with lock:                                   # ONE at a time per site
            stopped = self.stand_down(site)
            if stopped is not None:
                raise stopped
            wait = self._next_ok.get(site, 0.0) - self.clock()
            if wait > 0:
                await self.sleep(wait)
            rec = self.site_state(site).get("requests") or {}
            n = (int(rec.get("n", 0)) if rec.get("day") == self._day() else 0) + 1
            self._put(site, requests={"day": self._day(), "n": n})
            self.requests[site] = self.requests.get(site, 0) + 1
            try:
                try:
                    status, payload, retry_after = await call()
                finally:
                    self._next_ok[site] = self.clock() + self.delay      # END-to-start: a slow round-trip is not followed at once
            except BrowserTrouble as e:
                raise SiteStopped(f"{name} could not be searched because the browser it needs did not answer ({e}).", "browser") from e
            except (OSError, asyncio.TimeoutError, ValueError, aiohttp.ClientError) as e:
                # ClientError is NOT an OSError for ServerDisconnectedError, ClientPayloadError or ContentTypeError, so it is named here.
                self._back_off(site, "outage", None, f"could not be reached ({type(e).__name__})")
                raise SiteStopped(f"{name} could not be reached ({type(e).__name__}), so it is left alone for now.", "outage") from e
            ok = status == 200 and (text or isinstance(payload, dict)) or (text and status in (404, 410))
            if ok:
                self._put(site, fail_streak=0, needs_a_person=False)
                return status, payload
            if status == 429:
                kind, why = "rate", f"{name} says it is being asked too often"
            elif status in (401, 403) or (status == 200 and payload is None):
                kind, why = "challenge", f"{name} answered with something that is not its API (a bot check?)"
            elif status >= 500 or status == 0:
                kind, why = "outage", f"{name} answered {status}"
            else:
                kind, why = "shape", f"{name} answered {status}, which this search does not understand"
            self._back_off(site, kind, retry_after, why)
            raise SiteStopped(why + (", so it is left alone for now." if kind != "challenge" else
                                     ". Clear it in the browser yourself and search again; PrinterPilot never works around a check."), kind)


# ------------------------------------------------------------------------------------------------ Printables
async def http_post(body: dict[str, Any]) -> tuple[int, Any, float | None]:
    import aiohttp
    async with aiohttp.ClientSession(headers={"User-Agent": USER_AGENT}) as s:
        async with s.post(printables.ENDPOINT, json=body, timeout=aiohttp.ClientTimeout(total=30)) as r:
            ra = _retry_after(r.headers.get("Retry-After"))
            if "json" not in r.headers.get("Content-Type", ""):
                return r.status, None, ra                  # an HTML page is a challenge or an error, not GraphQL
            return r.status, await r.json(), ra


async def http_text(url: str) -> tuple[int, str, float | None]:
    import aiohttp
    async with aiohttp.ClientSession(headers={"User-Agent": USER_AGENT}) as s:
        async with s.get(url, timeout=aiohttp.ClientTimeout(total=30)) as r:
            return r.status, await r.text(), _retry_after(r.headers.get("Retry-After"))


def _retry_after(h: Any) -> float | None:
    try:
        v = float(h)
        return v if 0 < v < 7 * 86400 else None
    except (TypeError, ValueError):
        return None


def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


class PrintablesLive:
    name = "printables"

    def __init__(self, courtesy: Courtesy, *, post=http_post, text=http_text):
        self.c, self._post, self._text = courtesy, post, text

    async def _robots(self) -> None:
        last = float(self.c.site_state(self.name).get("robots_at", 0) or 0)
        if self.c.clock() - last < ROBOTS_TTL_S:
            return
        for url, path in (("https://www.printables.com/robots.txt", "/model/"), ("https://api.printables.com/robots.txt", "/graphql/")):
            status, body = await self.c.request(self.name, lambda u=url: self._text(u), text=True)
            if status == 200 and not makerworld.robots_allows(body, path):
                why = f"Printables' robots.txt now disallows {path}, so it was not searched."
                self.c._back_off(self.name, "robots", None, why)
                raise SiteStopped(why, "robots")
        self.c._put(self.name, robots_at=self.c.clock())

    async def search(self, query: str, limit: int = PRINTABLES_PAGE) -> list[IndexItem]:
        await self._robots()
        body = {"operationName": "Search", "query": printables.QUERY,
                "variables": {"q": query, "limit": min(limit, PRINTABLES_PAGE), "cursor": 0}}
        _, data = await self.c.request(self.name, lambda: self._post(body))
        rows = ((data.get("data") or {}).get("result") or {}).get("items")
        if not isinstance(rows, list):
            self.c._back_off(self.name, "shape", None, "answered in a shape this search does not know")
            raise SiteStopped("Printables answered in a shape this search does not know, so it is left alone for now.", "shape")
        stamp = _now()
        return [i for i in (printables.to_item(r, stamp) for r in rows if isinstance(r, dict)) if i is not None]

    async def close(self) -> None:
        return None


# ------------------------------------------------------------------------------------------------ MakerWorld
async def browser_fetcher() -> Any | None:
    """The person's cleared automation Chrome, if it is running; None on a machine without one."""
    import aiohttp
    try:
        async with aiohttp.ClientSession() as s:
            async with s.get(f"{BROWSER_ENDPOINT}/json/version", timeout=aiohttp.ClientTimeout(total=2)) as r:
                if r.status != 200:
                    return None
    except Exception:
        return None
    return makerworld.ChromeFetcher(BROWSER_ENDPOINT)


class MakerWorldLive:
    name = "makerworld"

    def __init__(self, courtesy: Courtesy, *, get_fetcher: Callable[[], Awaitable[Any]] = browser_fetcher):
        self.c, self._get, self._fetcher = courtesy, get_fetcher, None

    async def _f(self) -> Any:
        if self._fetcher is None:
            self._fetcher = await self._get()
            if self._fetcher is None:
                raise SiteStopped("MakerWorld was not searched: it needs the Chrome browser PrinterPilot uses for it (already signed past "
                                  "MakerWorld's check), and that browser is not running on this computer. The other sites were still searched.", "absent")
        return self._fetcher

    async def _guarded(self, fn: Callable[[Any], Awaitable[tuple[int, Any]]]) -> tuple[int, Any, float | None]:
        f = await self._f()
        try:
            s, d = await fn(f)
        except (TimeoutError, ConnectionError, asyncio.TimeoutError) as e:
            raise BrowserTrouble(str(e) or type(e).__name__) from e
        return s, d, None

    async def _robots(self) -> None:
        last = float(self.c.site_state(self.name).get("robots_at", 0) or 0)
        if self.c.clock() - last < ROBOTS_TTL_S:
            return
        for rp in ("/robots.txt", "/en/robots.txt"):
            status, text = await self.c.request(self.name, lambda p=rp: self._guarded(lambda f: f.fetch_text(p)), text=True)
            if status == 200 and "user-agent" in str(text).lower():
                bad = [p for p in (makerworld.LIST_PATH,) if not makerworld.robots_allows(text, p)]
                if bad:
                    why = f"MakerWorld's robots.txt now disallows {bad[0]}, so it was not searched."
                    self.c._back_off(self.name, "robots", None, why)
                    raise SiteStopped(why, "robots")
                self.c._put(self.name, robots_at=self.c.clock())
                return
        why = "MakerWorld's robots.txt could not be read, so it was not searched."
        self.c._back_off(self.name, "robots", None, why)
        raise SiteStopped(why, "robots")

    async def search(self, query: str, limit: int = MAKERWORLD_PAGE) -> list[IndexItem]:
        stopped = self.c.stand_down(self.name)
        if stopped is not None:
            raise stopped
        await self._f()                                  # no browser: say so BEFORE spending anything
        await self._robots()
        path = f"{makerworld.LIST_PATH}?keyword={quote(query)}&limit={min(limit, MAKERWORLD_PAGE)}&offset=0"
        _, data = await self.c.request(self.name, lambda: self._guarded(lambda f: f.fetch_json(path)))
        hits = data.get("hits")
        if not isinstance(hits, list):
            self.c._back_off(self.name, "shape", None, "answered in a shape this search does not know")
            raise SiteStopped("MakerWorld answered in a shape this search does not know, so it is left alone for now.", "shape")
        stamp = _now()
        return [i for i in (makerworld.to_item(h, stamp) for h in hits if isinstance(h, dict)) if i is not None]

    async def close(self) -> None:
        if self._fetcher is not None:
            try:
                await self._fetcher.close()
            except Exception:
                pass
            self._fetcher = None
