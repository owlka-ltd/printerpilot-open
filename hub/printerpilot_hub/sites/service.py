"""The hub side of "MakerWorld and Printables as native in-app screens" (docs/HUB-API-CONTRACT.md, "Model sites, native").

The hub fetches, caches and is polite; the phone and the Mac render. Every refusal is a plain sentence plus the site's
own page for what was asked (`fallback_url`), so the client opens the web view instead of meeting a dead end.

HOW EACH CALL IS MADE
  * Printables: one GraphQL POST from a plain client with an honest User-Agent (`search_index.live.http_post`).
  * MakerWorld design detail: one GET from a plain client with the same honest User-Agent (`http_get_json`).
  * every other MakerWorld call: the person's cleared automation Chrome (`search_index.live.browser_fetcher`,
    `makerworld.ChromeFetcher`). With no such Chrome, or when it reports trouble, or when a site shows the hub a
    bot check, the answer is `FetchViaClient` (HTTP 409): the client makes the SAME call in its own signed-in web
    session and posts the raw answer to `normalise`. Nothing here solves, waits out or retries a check.
  * the person's own lists (likes, collections, downloads) and MakerWorld downloads always go through the client:
    the session is the customer's, and MakerWorld's robots.txt disallows `/*/my` for a crawler anyway.

COURTESY, for EVERY live request including robots.txt and file downloads: `search_index.live.Courtesy` with its own
state file `sites-courtesy.json`, 1 s end-to-start, 2,000 requests per site per UTC day, 429/5xx backing off 15 min
doubling, 403/challenge 24 h. robots.txt is read before the first request of each day for every path family called.

THREAT MODEL: accidents. A site that changes shape, a Chrome that is gone, a runaway scroll loop (the cap and the
caches), a model whose licence would be missed (the licence is on every page, `commercial_ok` explicit), a download
link pointing somewhere unexpected (https + the site's own file hosts only, size-capped, streamed to disk). It is not
built to resist a hostile site or a deceptive client.
"""
from __future__ import annotations

import asyncio
import logging
import json
import os
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Awaitable, Callable
from urllib.parse import quote, urlparse

from .client_fetch import ClientFetchBroker
from ..library import LibraryError, LibraryStore, check_suffix, safe_file_name
from ..search_index import live
from ..search_index.live import Courtesy, SiteStopped
from ..search_index.makerworld import robots_allows
from . import filters, fit as fitmod, makerworld as mw, myminifactory as mmf, printables as pr, thingiverse as tv
from .common import profile_matches
from .keys import SiteKeys

log = logging.getLogger(__name__)

SITES = ("makerworld", "printables", "thingiverse", "myminifactory")
DELAY_S = 1.0
DAILY_CAP = 2000
TTL_LIST, TTL_MODEL, TTL_COMMENTS, TTL_SCHEMA = 600.0, 3600.0, 900.0, 7 * 86400.0
RECENT_MAX, RECENT_DAYS = 100, 30
MAX_DOWNLOAD_BYTES = 500 * 1024 * 1024
FIT_FILE_MAX_BYTES = 60 * 1024 * 1024        # a model downloaded only to measure it
FIT_CACHE_FILES, FIT_CACHE_BYTES = 200, 2 * 1024 ** 3
MEASURE_TRIES = 3                            # model files tried before "cannot read this model" (an unreadable one is passed over)
#: MakerWorld's signed download host. NOT YET OBSERVED: the hub never calls `f3mf` (it needs the person's sign-in) and
#: the automation Chrome on the Mac mini was not signed in so no signed URL has been seen. Only the site's own domains
#: are accepted until one is; a refusal names the host it got so the list can be corrected from evidence, not guessed.
#: Aliyun OSS / S3 hosts are deliberately NOT here yet.
MW_DOWNLOAD_HOSTS = ("makerworld.com", "bblmw.com", "bambulab.com")
NAMES = {"makerworld": mw.TITLE, "printables": pr.TITLE, "thingiverse": tv.TITLE, "myminifactory": mmf.TITLE}
WEB = {"makerworld": mw.WEB, "printables": pr.WEB, "thingiverse": tv.WEB, "myminifactory": mmf.WEB}
#: Sites read through their PUBLISHED API with PrinterPilot's own key, and the module holding each one's paths and parsers.
API_SITES: dict[str, Any] = {"thingiverse": tv, "myminifactory": mmf}
#: Sites reached through an official API with PrinterPilot's OWN key (`keys.py`). With no key they are listed, not native.
NO_KEY = {"thingiverse": ("Thingiverse needs PrinterPilot's own Thingiverse app key, which has not been set up on this hub yet, "
                          "so Thingiverse opens on its website for now."),
          "myminifactory": ("MyMiniFactory needs PrinterPilot's own MyMiniFactory API key, which has not been set up on this hub "
                            "yet, so MyMiniFactory opens on its website for now.")}
#: Official API with an issued key: robots.txt applies to crawlers. MyMiniFactory's robots.txt has `Disallow: /api/` for
#: `*`, yet it publishes this API (myminifactory.github.io/api-documentation) and issued PrinterPilot a key for it; its API
#: guidelines (myminifactory.com/pages/api-guidelines, read) allow browsing in an app that links the object page and
#: credits the designer, with downloads only for a signed-in person (both done here). ONLY
#: `_api` (authenticated calls to the documented endpoints, carrying the key) skips the check; every page, image or
#: anonymous request still reads robots.txt first. Pacing (1 s end-to-start, 2,000 a day) and the honest UA apply.
ROBOTS_EXEMPT_KEYED_API = frozenset({"myminifactory"})
#: MyMiniFactory gives a file only to a signed-in PERSON ("download_url: Available ONLY with Oauth connected User. Not with
#: API key."), so a file is downloaded from his own session on the site's page, never by the hub.
MMF_SIGN_IN = ("MyMiniFactory gives its files only to a signed-in account, so download it on its page: sign in there, tap "
               "Download, and PrinterPilot keeps the file in your Library.")


#: A file in the hub's config folder naming the sites to switch off, one per line ("makerworld", "printables", "thingiverse",
#: "myminifactory"; # starts a comment). A site named here is not listed, searched, opened or downloaded from.
OFF_FILE = "model_sites_off"


def sites_switched_off(config_dir: Path | None = None) -> frozenset[str]:
    """The sites named in `OFF_FILE`. No file means none. An unknown name is logged, so a spelling mistake is not silent. A file
    that is there but cannot be read switches EVERY site off: someone asked for something to be off, and we cannot tell what."""
    if config_dir is None:
        from .. import paths
        config_dir = paths.config_dir()
    try:
        text = (Path(config_dir) / OFF_FILE).read_text()
    except FileNotFoundError:
        return frozenset()
    except (OSError, UnicodeDecodeError):
        log.warning("%s is there but could not be read, so every model site is off", OFF_FILE)
        return frozenset(SITES)
    named = {line.split("#", 1)[0].strip().lower() for line in text.splitlines()} - {""}
    if named - set(SITES):
        log.warning("%s names sites this hub does not know: %s", OFF_FILE, ", ".join(sorted(named - set(SITES))))
    return frozenset(named & set(SITES))


class SiteRefused(Exception):
    """A plain sentence for the customer, an HTTP status, and the site's own page to open instead."""

    def __init__(self, status: int, reason: str, fallback_url: str, fix: str = "", **extra: Any):
        super().__init__(reason)
        self.status, self.reason, self.fallback_url, self.fix, self.extra = status, reason, fallback_url, fix, extra

    def body(self) -> dict[str, Any]:
        return {"error": self.reason, "reason": self.reason, "fix": self.fix or "Open it on the site instead.",
                "fallback_url": self.fallback_url, **self.extra}


class Unmeasurable(SiteRefused):
    """422: this model has no file PrinterPilot can lay copies out from, said in plain words (too big, several plates, not a
    model). Not the site refusing: `fits` turns it into an "unknown" answer and the measure route into a 422."""

    def __init__(self, reason: str, fallback_url: str):
        super().__init__(422, reason, fallback_url, "Add it to your Library and open it in Make to see what it needs.")


class FetchViaClient(Exception):
    """409: the client makes this one call in its own web session and posts the answer to `normalise` as `kind`."""

    def __init__(self, site: str, method: str, path: str, kind: str, reason: str, fallback_url: str,
                 body: Any = None, context: dict[str, Any] | None = None):
        super().__init__(reason)
        origin = mw.ORIGIN if site == "makerworld" else "https://api.printables.com"
        call: dict[str, Any] = {"site": site, "origin": origin, "method": method, "path": path}
        if body is not None:
            call["body"] = body
        self.payload = {"fetch_via_client": call, "kind": kind, "context": context or {}, "reason": reason,
                        "fallback_url": fallback_url}


# ---------------------------------------------------------------------------------------------- plain transports
async def http_get_json(url: str, headers: dict[str, str] | None = None) -> tuple[int, Any, float | None]:
    """GET with the honest User-Agent. A reply that is not JSON comes back as None (a bot check shows up that way).
    `headers` carries an API key for a keyed site (Thingiverse), only ever to that site's own API host."""
    import aiohttp
    async with aiohttp.ClientSession(headers={"User-Agent": pr.USER_AGENT, "Accept": "application/json"}) as s:
        async with s.get(url, headers=headers, timeout=aiohttp.ClientTimeout(total=30)) as r:
            ra = live._retry_after(r.headers.get("Retry-After"))
            if "json" not in r.headers.get("Content-Type", ""):
                return r.status, None, ra
            return r.status, await r.json(), ra


async def http_download(url: str, dest: Path, cap: int, headers: dict[str, str] | None = None
                        ) -> tuple[int, dict[str, Any] | None, float | None]:
    """Stream `url` to `dest`, never more than `cap` bytes. (status, {"bytes", "too_big"?, "content_type"}, retry_after).
    `headers` (Thingiverse's key) go to the API's tracked download only; aiohttp drops Authorization on a redirect to another
    host, so the CDN the API redirects to never sees the key."""
    import aiohttp
    async with aiohttp.ClientSession(headers={"User-Agent": pr.USER_AGENT}) as s:
        async with s.get(url, headers=headers, timeout=aiohttp.ClientTimeout(total=600, sock_read=60)) as r:
            ra = live._retry_after(r.headers.get("Retry-After"))
            if r.status != 200:
                return r.status, None, ra
            length = r.headers.get("Content-Length")
            if length and length.isdigit() and int(length) > cap:
                return 200, {"bytes": int(length), "too_big": True}, ra
            n = 0
            with dest.open("wb") as out:
                async for chunk in r.content.iter_chunked(1 << 20):
                    n += len(chunk)
                    if n > cap:
                        return 200, {"bytes": n, "too_big": True}, ra
                    out.write(chunk)
            return 200, {"bytes": n, "content_type": r.headers.get("Content-Type", "")}, ra


def host_allowed(url: Any, hosts: tuple[str, ...]) -> bool:
    """https, and the host is one of `hosts` or a subdomain of one. Anything else is refused before any request."""
    try:
        p = urlparse(str(url or ""))
    except ValueError:
        return False
    h = (p.hostname or "").lower()
    return p.scheme == "https" and bool(h) and any(h == x or h.endswith("." + x) for x in hosts)


def _flat_photos(page: Any) -> Any:
    """A saved MakerWorld page from before this change carries each profile's `photo` as {url, by}; the app reads a string,
    and the saved copy is exactly what is served when MakerWorld cannot be asked. Flattened on the way out, so no old copy
    can fail the page again."""
    if isinstance(page, dict):
        for p in page.get("profiles") or []:
            ph = p.get("photo") if isinstance(p, dict) else None
            if isinstance(ph, dict):
                p["photo"] = ph.get("url") if isinstance(ph.get("url"), str) else None
                if isinstance(ph.get("by"), str) and ph["by"]:
                    p.setdefault("photo_by", ph["by"])
                if p["photo"] is None:
                    p.pop("photo")
    return page


# ---------------------------------------------------------------------------------------------- recently viewed
class RecentStore:
    """Every model page viewed, newest first, at most 100 and 30 days, so it opens OFFLINE (`stale: true`)."""

    def __init__(self, path: Path, clock: Callable[[], float] = time.time):
        self.path, self.clock = path, clock
        self._lock = threading.Lock()

    def _db(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.path)
        db.execute("CREATE TABLE IF NOT EXISTS recent (key TEXT PRIMARY KEY, at REAL, card TEXT, page TEXT)")
        return db

    def put(self, page: dict[str, Any]) -> None:
        key = f"{page['site']}:{page['id']}"
        img = (page.get("images") or [{}])[0]
        d = page.get("designer") or {}
        card = {"site": page["site"], "id": page["id"], "title": page.get("title"), "url": page.get("url"),
                "image": img.get("thumb") or img.get("url"),
                "designer": {"id": d.get("id"), "name": d.get("name"), "avatar": d.get("avatar")},
                "likes": (page.get("stats") or {}).get("likes"), "downloads": (page.get("stats") or {}).get("downloads"),
                "prints": (page.get("stats") or {}).get("prints"), "rating": (page.get("stats") or {}).get("rating"),
                "multicolour": None, "paid": bool(page.get("paid")), "badges": []}
        with self._lock:
            db = self._db()
            try:
                with db:
                    db.execute("INSERT OR REPLACE INTO recent VALUES (?,?,?,?)", (key, self.clock(), json.dumps(card), json.dumps(page)))
                    db.execute("DELETE FROM recent WHERE at < ?", (self.clock() - RECENT_DAYS * 86400,))
                    db.execute("DELETE FROM recent WHERE key NOT IN (SELECT key FROM recent ORDER BY at DESC LIMIT ?)", (RECENT_MAX,))
            finally:
                db.close()

    def get(self, site: str, mid: str) -> dict[str, Any] | None:
        with self._lock:
            db = self._db()
            try:
                row = db.execute("SELECT page, at FROM recent WHERE key = ? AND at >= ?",
                                 (f"{site}:{mid}", self.clock() - RECENT_DAYS * 86400)).fetchone()
            finally:
                db.close()
        return _flat_photos(json.loads(row[0])) if row else None

    def cards(self) -> list[dict[str, Any]]:
        with self._lock:
            db = self._db()
            try:
                rows = db.execute("SELECT card FROM recent WHERE at >= ? ORDER BY at DESC LIMIT ?",
                                  (self.clock() - RECENT_DAYS * 86400, RECENT_MAX)).fetchall()
            finally:
                db.close()
        return [json.loads(r[0]) for r in rows]


# ---------------------------------------------------------------------------------------------- the service
Printers = Callable[[], Awaitable[list[dict[str, Any]]]]


async def _no_beds() -> list[dict[str, Any]]:
    return []


class SitesService:
    def __init__(self, data_dir: Path, *, printers: Printers, filaments: Printers,
                 courtesy: Courtesy | None = None, post: Callable[..., Awaitable[Any]] = live.http_post,
                 text: Callable[..., Awaitable[Any]] = live.http_text, get_json: Callable[..., Awaitable[Any]] = http_get_json,
                 get_fetcher: Callable[[], Awaitable[Any]] = live.browser_fetcher,
                 download: Callable[..., Awaitable[Any]] = http_download, clock: Callable[[], float] = time.time,
                 max_download: int = MAX_DOWNLOAD_BYTES, beds: Printers = _no_beds, keys: SiteKeys | None = None,
                 switched_off: Callable[[], frozenset[str]] | None = None):
        self.dir = Path(data_dir)
        self.c = courtesy or Courtesy(self.dir / "sites-courtesy.json", delay=DELAY_S, daily_cap=DAILY_CAP, clock=clock)
        self._post, self._text, self._get_json, self._get_fetcher, self._download = post, text, get_json, get_fetcher, download
        self.clock = clock
        self.max_download = max_download
        self._printers_src, self._filaments_src = printers, filaments
        self._beds_src = beds                     # [{printer_id, name, bed: copies.Bed | None, height_mm}], his printers
        self.files_dir = self.dir / "sites-files"
        self._fits_path = self.dir / "sites-fits.json"
        self._fits_lock = asyncio.Lock()
        self._file_locks: dict[str, asyncio.Lock] = {}
        self._fetcher: Any = None
        self._cache: dict[str, tuple[float, Any]] = {}
        # One live fetch per listing at a time: the app's prefetch (when the Make tab opens) and the screen's own request
        # for the same first page share ONE trip to the site instead of making two.
        self._inflight: dict[str, asyncio.Future[Any]] = {}
        self._warming: set[str] = set()
        self._warm_task: asyncio.Future[Any] | None = None
        self._long_path = self.dir / "sites-cache.json"
        self.recent = RecentStore(self.dir / "sites-recent.sqlite", clock)
        self.keys = keys or SiteKeys()
        # Read on every call, so switching a site off or on needs no restart (`sites_switched_off`).
        self.switched_off = switched_off or sites_switched_off
        # The chat's hand-over to a connected app's own signed-in session (client_fetch.py). In memory only.
        self.client_fetch = ClientFetchBroker()

    async def close(self) -> None:
        if self._fetcher is not None:
            try:
                await self._fetcher.close()
            except Exception:      # noqa: BLE001 - a browser that is already gone is not an error at shutdown
                pass
            self._fetcher = None

    # ---- caches ---------------------------------------------------------------------------------------------
    def _cached(self, key: str) -> Any:
        hit = self._cache.get(key)
        if hit and hit[0] > self.clock():
            return hit[1]
        if key.startswith("long:"):
            try:
                d = json.loads(self._long_path.read_text())
                e = d.get(key)
                if e and float(e["until"]) > self.clock():
                    self._cache[key] = (float(e["until"]), e["value"])
                    return e["value"]
            except (OSError, ValueError, KeyError, TypeError):
                return None
        return None

    def _store(self, key: str, value: Any, ttl: float) -> Any:
        until = self.clock() + ttl
        self._cache[key] = (until, value)
        if len(self._cache) > 500:                        # a long session of scrolling must not grow without bound
            now = self.clock()
            for k in [k for k, (u, _) in self._cache.items() if u <= now]:
                self._cache.pop(k, None)
        if key.startswith("long:"):
            try:
                d = json.loads(self._long_path.read_text()) if self._long_path.exists() else {}
                d[key] = {"until": until, "value": value}
                tmp = self._long_path.with_suffix(".tmp")
                self._long_path.parent.mkdir(parents=True, exist_ok=True)
                tmp.write_text(json.dumps(d))
                os.replace(tmp, self._long_path)
            except (OSError, ValueError):
                pass                                        # losing the disk copy costs one re-fetch next week
        return value

    # ---- courtesy + robots ----------------------------------------------------------------------------------
    def _stopped(self, site: str, e: SiteStopped, fallback: str, client_call: tuple[str, str, Any, str] | None,
                 context: dict[str, Any] | None = None) -> Exception:
        """A SiteStopped -> what the client is told. A check shown to the HUB, or the hub's browser missing, is the
        client's to try in its own session (409). Anything else (rate, outage, cap, robots, shape) is a 503."""
        if client_call and e.kind in ("challenge", "browser", "absent"):
            method, path, body, kind = client_call
            return FetchViaClient(site, method, path, kind, e.reason, fallback, body=body, context=context)
        return SiteRefused(503, e.reason, fallback, kind=e.kind)

    async def _robots(self, site: str) -> None:
        st = self.c.site_state(site)
        if self.c.clock() - float(st.get("robots_at", 0) or 0) < live.ROBOTS_TTL_S:
            return
        if site == "printables":
            checks = [("https://www.printables.com/robots.txt", ("/model/",)), ("https://api.printables.com/robots.txt", ("/graphql/",))]
        elif site in API_SITES:
            checks = [API_SITES[site].ROBOTS]
        else:
            # The root answers 307 to /en/robots.txt; the plain client follows it (measured).
            checks = [(mw.ORIGIN + "/robots.txt", mw.PATH_FAMILIES)]
        for url, paths in checks:
            status, body = await self.c.request(site, lambda u=url: self._text(u), text=True)
            if status == 200 and "user-agent" in str(body).lower():
                bad = [p for p in paths if not robots_allows(str(body), p)]
                if bad:
                    why = f"{NAMES[site]}'s robots.txt now disallows {bad[0]}, so PrinterPilot does not ask for it."
                    self.c._back_off(site, "robots", None, why)
                    raise SiteStopped(why, "robots")
            elif status not in (404, 410):              # 404/410 is "no rules" (RFC 9309); a page that is not robots is not
                why = f"{NAMES[site]}'s robots.txt could not be read, so PrinterPilot does not ask it for anything yet."
                self.c._back_off(site, "robots", None, why)
                raise SiteStopped(why, "robots")
        self.c._put(site, robots_at=self.c.clock())

    @staticmethod
    def _not_found_is_an_answer(call: Callable[[], Awaitable[tuple[int, Any, Any]]]) -> Callable[[], Awaitable[tuple[int, Any, Any]]]:
        """A 404 is a deleted model or a wrong id, not the site asking us to stop: it must not back the whole site off.
        `Courtesy` backs off anything but a clean answer, so a 404 is handed to it as a marker answer instead."""
        async def wrapped() -> tuple[int, Any, Any]:
            status, payload, ra = await call()
            if status == 404:
                return 200, {"__not_found__": True}, ra
            return status, payload, ra
        return wrapped

    async def _printables(self, body: dict[str, Any], fallback: str, kind: str = "cards",
                          context: dict[str, Any] | None = None) -> dict[str, Any]:
        self._check("printables")                   # its printer list is asked for by other sites' screens too
        client_call = ("POST", "/graphql/", body, kind)
        try:
            await self._robots("printables")
            _, data = await self.c.request("printables", lambda: self._post(body))
        except SiteStopped as e:
            raise self._stopped("printables", e, fallback, client_call, context) from e
        return data

    async def _mw_plain(self, path: str, fallback: str, kind: str) -> dict[str, Any]:
        try:
            await self._robots("makerworld")
            _, data = await self.c.request("makerworld", self._not_found_is_an_answer(lambda: self._get_json(mw.ORIGIN + path)))
        except SiteStopped as e:
            raise self._stopped("makerworld", e, fallback, ("GET", path, None, kind)) from e
        return data

    async def _mw_browser(self, path: str, fallback: str, kind: str, context: dict[str, Any] | None = None) -> dict[str, Any]:
        stopped = self.c.stand_down("makerworld")
        if stopped is not None:
            raise self._stopped("makerworld", stopped, fallback, ("GET", path, None, kind), context)
        if self._fetcher is None:
            self._fetcher = await self._get_fetcher()
        if self._fetcher is None:
            raise FetchViaClient("makerworld", "GET", path, kind,
                                 "The browser the hub uses for MakerWorld is not running, so this comes through your own MakerWorld session.",
                                 fallback, context=context)

        async def call() -> tuple[int, Any, None]:
            try:
                s, d = await self._fetcher.fetch_json(path)
            except (TimeoutError, ConnectionError, asyncio.TimeoutError) as e:
                raise live.BrowserTrouble(str(e) or type(e).__name__) from e
            return s, d, None

        try:
            await self._robots("makerworld")
            _, data = await self.c.request("makerworld", self._not_found_is_an_answer(call))
        except SiteStopped as e:
            if e.kind == "browser":
                f, self._fetcher = self._fetcher, None
                try:
                    await f.close()
                except Exception:      # noqa: BLE001
                    pass
            raise self._stopped("makerworld", e, fallback, ("GET", path, None, kind), context) from e
        return data

    async def _api(self, site: str, path: str, fallback: str) -> dict[str, Any]:
        """One call to a site's PUBLISHED API with PrinterPilot's own key (`API_SITES`), through Courtesy and robots. Thingiverse
        takes the key as a bearer header, MyMiniFactory as the `key` query parameter (added here, at the moment of the call,
        so no URL that carries it is ever stored, logged or returned). A list answer comes back wrapped as `{"items": [...]}`
        (Courtesy only takes an object). Never `FetchViaClient`: the app holds no session for these sites, so a refusal is a
        503 with the website as the way on."""
        key = self.keys.get(site)
        if key is None:
            raise SiteRefused(503, NO_KEY[site], fallback, kind="no_key")
        m = API_SITES[site]
        if site == "thingiverse":
            url, headers = m.API + path, {"Authorization": f"Bearer {key}"}
        else:
            url, headers = m.API + path + ("&" if "?" in path else "?") + "key=" + quote(key, safe=""), None

        async def call() -> tuple[int, Any, Any]:
            status, data, ra = await (self._get_json(url, headers=headers) if headers else self._get_json(url))
            if status == 404:
                return 200, {"__not_found__": True}, ra
            if status in (401, 403) and isinstance(data, dict):
                # The API's own JSON "your key is wrong": about OUR key, not the site asking us to stop (a bot check is not JSON).
                return 200, {"__bad_key__": True}, ra
            if status == 200 and isinstance(data, list):
                return 200, {"items": data}, ra
            return status, data, ra
        try:
            if site not in ROBOTS_EXEMPT_KEYED_API:
                await self._robots(site)
            _, data = await self.c.request(site, call)
        except SiteStopped as e:
            raise SiteRefused(503, e.reason, fallback, kind=e.kind) from e
        if data.get("__bad_key__"):
            raise SiteRefused(503, f"{NAMES[site]} refused PrinterPilot's own key (it may have been revoked), so {NAMES[site]} "
                                   "opens on its website for now.", fallback, kind="no_key")
        return data

    def _check(self, site: str) -> None:
        if site not in SITES:
            raise SiteRefused(404, "PrinterPilot does not know that site.", "https://makerworld.com/en")
        if site not in self.site_ids():
            raise SiteRefused(404, f"{NAMES[site]} is switched off on this hub.", WEB[site],
                              f"Take it out of {OFF_FILE} in the hub's config folder to use it again.", kind="off")

    def site_ids(self) -> tuple[str, ...]:
        """The sites this hub uses: all of them, less any the person switched off."""
        off = self.switched_off()
        return tuple(s for s in SITES if s not in off)

    # ---- his printers ----------------------------------------------------------------------------------------
    async def _printables_printers(self) -> list[dict[str, str]] | None:
        got = self._cached("long:printables:printers")
        if got is not None:
            return got
        try:
            data = await self._printables({"operationName": "Printers", "query": pr.PRINTERS, "variables": {}}, pr.WEB)
        except (SiteRefused, FetchViaClient):
            return None                                   # matching is then unknown, not "no match"
        rows = pr.printers_from(data)
        return self._store("long:printables:printers", rows, TTL_SCHEMA) if rows else None

    async def _long(self, key: str, op: str, query: str, parse: Callable[[Any], Any]) -> Any:
        got = self._cached(f"long:printables:{key}")
        if got is not None:
            return got
        try:
            data = await self._printables({"operationName": op, "query": query, "variables": {}}, pr.WEB)
        except (SiteRefused, FetchViaClient):
            return None
        rows = parse(data)
        return self._store(f"long:printables:{key}", rows, TTL_SCHEMA) if rows else None

    async def my_printers(self) -> list[dict[str, Any]]:
        return filters.my_printers(await self._printers_src(), printables_printers=await self._printables_printers())

    async def sites(self) -> dict[str, Any]:
        printers = await self.my_printers()
        out = []
        for site in self.site_ids():
            st = self.c.stand_down(site)
            why = st.reason if st is not None and st.kind != "challenge" else None
            # `needs_key`: this hub cannot reach the site at all until its key is set, so Make leaves the site out. `why_not` alone
            # cannot say that: it also carries a stand-down that will pass.
            needs_key = site in NO_KEY and self.keys.get(site) is None
            if needs_key and why is None:
                why = NO_KEY[site]
            if site == "makerworld" and why is None:
                if self._fetcher is None:
                    self._fetcher = await self._get_fetcher()
                if self._fetcher is None:
                    why = ("The hub's MakerWorld browser is not running, so MakerWorld lists come through your own "
                           "MakerWorld session in the app. Model pages still come from the hub.")
            out.append({"site": site, "title": NAMES[site], "native": True, "needs_key": needs_key, "why_not": why,
                        "signed_in": None, "web_url": WEB[site]})
        return {"sites": out, "my_printers": [filters.public_printer(p) for p in printers],
                "my_filaments": await self._filaments_src()}

    # ---- browse ----------------------------------------------------------------------------------------------
    async def browse(self, site: str) -> dict[str, Any]:
        self._check(site)
        self.warm_default_feed(site)
        # Thingiverse filters by none of his printers, so it does not ask Printables for its printer list.
        printers = [] if site in API_SITES else await self.my_printers()
        if site == "makerworld":
            chips = [{"id": "trending", "title": "Trending", "kind": "feed"}] + [
                {"id": f"category:{cid}", "title": t, "kind": "category"} for cid, t, _ in mw.CATEGORIES]
            return {"chips": chips, "sorts": [{"id": i, "title": t} for i, t in mw.SORTS],
                    "search_sorts": [{"id": i, "title": t} for i, t in mw.SEARCH_SORTS],
                    "filters": filters.schema(site, printers=printers)}
        if site in API_SITES:
            m = API_SITES[site]
            cats = await self._api_categories(site)
            chips = [{"id": i, "title": t, "kind": "feed"} for i, t in m.FEEDS] + [
                {"id": f"category:{c['id']}", "title": c["title"], "kind": "category"} for c in cats]
            return {"chips": chips, "sorts": [{"id": i, "title": t} for i, t in m.BROWSE_SORTS],
                    "search_sorts": [{"id": i, "title": t} for i, t in m.SEARCH_SORTS],
                    "filters": filters.schema(site, printers=printers)}
        cats = await self._long("categories", "Categories", pr.CATEGORIES, pr.top_categories) or []
        lic = await self._long("licences", "Licenses", pr.LICENSES, pr.licences_from)
        chips = [{"id": i, "title": t, "kind": "feed"} for i, t in pr.FEEDS] + [
            {"id": f"category:{c['id']}", "title": c["title"], "kind": "category"} for c in cats]
        return {"chips": chips, "sorts": [{"id": i, "title": t} for i, t, _ in pr.BROWSE_SORTS],
                "search_sorts": [{"id": i, "title": t} for i, t, _ in pr.SEARCH_SORTS],
                "filters": filters.schema(site, printers=printers, licences=lic)}

    async def _api_categories(self, site: str) -> list[dict[str, str]]:
        got = self._cached(f"long:{site}:categories")
        if got is not None:
            return got
        try:
            data = await self._api(site, "/categories?per_page=100", WEB[site])
        except SiteRefused:
            return []                                      # chips are a nicety; the feeds still work
        rows = API_SITES[site].categories_from(data)
        return self._store(f"long:{site}:categories", rows, TTL_SCHEMA) if rows else []

    def _models_fallback(self, site: str, q: dict[str, Any]) -> str:
        words = str(q.get("q") or "").strip()
        chip = str(q.get("chip") or "")
        if site in API_SITES:
            return API_SITES[site].web_search(words)
        if site == "makerworld":
            if words:
                return f"{mw.WEB}/search/models?keyword={quote(words)}"
            if chip.startswith("category:"):
                slug = next((s for cid, _, s in mw.CATEGORIES if f"category:{cid}" == chip), "")
                return f"{mw.WEB}/3d-models/{slug}" if slug else f"{mw.WEB}/3d-models"
            return mw.WEB
        if words:
            return f"{pr.WEB}/search/models?q={quote(words)}"
        return f"{pr.WEB}/model"

    async def models(self, site: str, q: dict[str, Any]) -> dict[str, Any]:
        self._check(site)
        # "Trending" IS the default feed on both sites, so a request that names it is the same listing as one that names
        # nothing. Without this the Mac (which selects its first chip) and the phone (which selects none) fetched the
        # same page twice, and the warm-up below could not be shared with the Mac's request.
        if q.get("chip") == ("popular" if site in API_SITES else "trending"):
            q = {k: v for k, v in q.items() if k != "chip"}
        fallback = self._models_fallback(site, q)
        key = f"models:{site}:" + json.dumps(sorted((k, str(v)) for k, v in q.items()))
        hit = self._cached(key)
        if hit is not None:
            return self._with_card_fits(hit)
        return self._with_card_fits(await self._models_shared(site, q, fallback, key))

    async def _models_shared(self, site: str, q: dict[str, Any], fallback: str, key: str) -> dict[str, Any]:
        """`_models_live`, but a second caller for the same listing waits for the first instead of fetching again. The
        site is asked once whoever is waiting, so this can only make the hub MORE polite."""
        running = self._inflight.get(key)
        if running is not None:
            return await asyncio.shield(running)
        fut: asyncio.Future[Any] = asyncio.ensure_future(self._models_live(site, q, fallback, key))
        self._inflight[key] = fut
        fut.add_done_callback(lambda f, k=key: (self._inflight.pop(k, None), f.exception() if not f.cancelled() else None))
        return await asyncio.shield(fut)

    def warm_default_feed(self, site: str) -> None:
        """Start fetching a site's default first page in the background, so the app's request (which follows within a
        second of opening Online models) finds it cached or in flight. Idempotent and polite: nothing when the page is
        already cached, nothing while one fetch is running, and the same pacing, robots check and daily cap as any request.
        A failure is the app's own request's to report, so it is swallowed here."""
        key = f"models:{site}:" + json.dumps([])
        if self._cached(key) is not None or key in self._inflight or site in self._warming:
            return
        self._warming.add(site)

        async def go() -> None:
            try:
                await self.models(site, {})
            except Exception:      # noqa: BLE001 - a warm-up that fails changes nothing; the real request reports
                pass
            finally:
                self._warming.discard(site)

        self._warm_task = asyncio.ensure_future(go())

    async def _models_live(self, site: str, q: dict[str, Any], fallback: str, key: str) -> dict[str, Any]:
        printers = [] if site in API_SITES else await self.my_printers()
        words = str(q.get("q") or "").strip()[:200]
        chip = str(q.get("chip") or "")
        sort = str(q.get("sort") or "")
        cursor = str(q.get("cursor") or "")
        if site in API_SITES:
            m = API_SITES[site]
            page = int(cursor) if cursor.isdigit() and int(cursor) > 0 else 1
            sorts = {i for i, _ in (m.SEARCH_SORTS if words else m.BROWSE_SORTS)}
            order = sort if sort in sorts else m.default_order(bool(words), chip)
            featured = chip == "featured" or "featured" in filters._csv(q, "tag")
            category = chip.split(":", 1)[1] if chip.startswith("category:") else ""
            data = await self._api(site, m.search_path(words, page=page, sort=order, category=category, featured=featured), fallback)
            got = m.cards_from(data, page)
            if got is None:
                raise SiteRefused(502, f"{NAMES[site]} answered in a shape PrinterPilot does not know.", fallback)
            items, nxt, total = got
            return self._store(key, {"items": items, "cursor": nxt, "total": total, "stale": False, "notes": []}, TTL_LIST)
        if site == "makerworld":
            params, notes = filters.makerworld_params(q, printers)
            offset = int(cursor) if cursor.isdigit() else 0
            sorts = {i for i, _ in (mw.SEARCH_SORTS if words else mw.SORTS)}
            order = sort if sort in sorts else ("score" if words else "hotScore")
            base: dict[str, Any] = {"keyword": words or None, "limit": mw.PAGE, "offset": offset, "orderBy": order}
            if chip.startswith("category:"):
                base["categories"] = chip.split(":", 1)[1]
            path = mw.list_path({**base, **params})
            data = await self._mw_browser(path, fallback, "cards", context={"offset": offset, "notes": notes})
            got = mw.cards_from(data, offset)
            if got is None:
                raise SiteRefused(502, "MakerWorld answered in a shape PrinterPilot does not know.", fallback)
            items, nxt, total = got
            return self._store(key, {"items": items, "cursor": nxt, "total": total, "stale": False, "notes": notes}, TTL_LIST)
        mats = await self._long("materials", "Materials", pr.MATERIALS, pr.materials_from) if q.get("my_filament") else None
        lic = await self._long("licences", "Licenses", pr.LICENSES, pr.licences_from) if q.get("licence") else None
        fil = await self._filaments_src() if q.get("my_filament") else []
        v, notes = filters.printables_vars(q, printers, licences=lic, materials=mats, my_filaments=fil)
        if chip.startswith("category:"):
            v["categoryId"] = chip.split(":", 1)[1]
        if chip == "featured":
            v["featured"] = True
        if words:
            orders = {i: s for i, _, s in pr.SEARCH_SORTS}
            offset = int(cursor) if cursor.isdigit() else 0
            body = {"operationName": "SearchModels", "query": pr.SEARCH,
                    "variables": {"query": words, "limit": pr.PAGE, "cursor": offset, "ordering": orders.get(sort, "best_match"), **v}}
        else:
            orders = {i: s for i, _, s in pr.BROWSE_SORTS}
            order = orders.get(sort) or ("-first_publish" if chip == "newest" else "trending")
            body = {"operationName": "ModelList", "query": pr.LIST,
                    "variables": {"limit": pr.PAGE, "cursor": cursor or None, "ordering": order, **v}}
            offset = 0
        data = await self._printables(body, fallback, "cards", context={"offset": offset, "notes": notes})
        got = pr.cards_from(data)
        if got is None:
            raise SiteRefused(502, "Printables answered in a shape PrinterPilot does not know.", fallback)
        items, nxt, total = got
        if words:
            nxt = str(offset + len(items)) if len(items) >= pr.PAGE and (total is None or offset + len(items) < total) else None
        return self._store(key, {"items": items, "cursor": nxt, "total": total, "stale": False, "notes": notes}, TTL_LIST)

    # ---- one model -------------------------------------------------------------------------------------------
    async def _with_matches(self, page: dict[str, Any]) -> dict[str, Any]:
        if not page.get("profiles") and page["site"] != "makerworld":
            return page                               # nothing to match (Thingiverse has no print profiles)
        printers = await self.my_printers()
        fil = await self._filaments_src()
        for p in page.get("profiles") or []:
            names = [p.get("printer") or ""] + list(p.get("also_for") or [])
            p["matches"] = profile_matches(site_printer_names=names, nozzle_mm=p.get("nozzle_mm"),
                                           materials=p.get("colours") or [], my_printers=printers, my_filaments=fil,
                                           site=page["site"])
        if page["site"] == "makerworld":
            targets = await self._targets()
            for p in page.get("profiles") or []:
                p["matches"]["fits"] = fitmod.profile_fits(p, targets)
            fitting = [r["printer_id"] for r in fitmod.makerworld_rows(page, targets) if r["verdict"] == "fits"]
            if targets:
                await self._remember_fit(page["site"], page["id"], fitting)
        return page

    def _model_url(self, site: str, mid: str) -> str:
        return {"makerworld": mw.model_url, "thingiverse": tv.model_url, "myminifactory": mmf.model_url}.get(site, pr.model_url)(mid)

    async def model(self, site: str, mid: str) -> dict[str, Any]:
        self._check(site)
        mid = str(mid).strip()
        fallback = self._model_url(site, mid)
        if not mid.isdigit():
            raise SiteRefused(404, "That is not a model id this site uses.", fallback)
        key = f"model:{site}:{mid}"
        hit = self._cached(key)
        if hit is not None:
            return hit
        try:
            if site in API_SITES:
                m = API_SITES[site]
                detail_path, files_path = m.model_paths(mid)
                thing = await self._api(site, detail_path, fallback)
                if thing.get("__not_found__"):
                    raise SiteRefused(404, f"{NAMES[site]} has no model with that id (it may have been removed).", fallback)
                files = await self._api(site, files_path, fallback)
                page = m.model_page(thing, {} if files.get("__not_found__") else files)
            elif site == "makerworld":
                data = await self._mw_plain(mw.DETAIL + mid, fallback, "model")
                if data.get("__not_found__"):
                    raise SiteRefused(404, "MakerWorld has no model with that id (it may have been removed).", fallback)
                page = mw.model_page(data)
            else:
                data = await self._printables({"operationName": "ModelDetail", "query": pr.DETAIL, "variables": {"id": mid}},
                                              fallback, "model")
                if isinstance(data.get("data"), dict) and data["data"].get("print") is None and not data.get("errors"):
                    raise SiteRefused(404, "Printables has no model with that id (it may have been removed).", fallback)
                page = pr.model_page(data)
        except (SiteRefused, FetchViaClient) as e:
            old = self.recent.get(site, mid)
            if old is not None and not (isinstance(e, SiteRefused) and e.status == 404):
                old["stale"] = True
                if isinstance(e, FetchViaClient):
                    old["refresh_via_client"] = e.payload["fetch_via_client"]
                return old
            raise
        if page is None:
            raise SiteRefused(502, f"{NAMES[site]} answered in a shape PrinterPilot does not know.", fallback)
        page["comments_preview"] = await self._comments_preview(site, mid)
        page = await self._with_matches(page)
        self.recent.put(page)
        return self._store(key, page, TTL_MODEL)

    async def _comments_preview(self, site: str, mid: str) -> list[dict[str, Any]]:
        """The first three comments, if they can be had without the client. Never a reason to fail the page."""
        try:
            return (await self.comments(site, mid, ""))["items"][:3]
        except (SiteRefused, FetchViaClient):
            return []

    async def comments(self, site: str, mid: str, cursor: str) -> dict[str, Any]:
        self._check(site)
        fallback = self._model_url(site, mid)
        offset = int(cursor) if str(cursor).isdigit() else 0
        key = f"comments:{site}:{mid}:{offset}"
        hit = self._cached(key)
        if hit is not None:
            return hit
        if site in API_SITES:
            if not str(mid).isdigit():
                raise SiteRefused(404, "That is not a model id this site uses.", fallback)
            page_no = offset // 20 + 1
            data = await self._api(site, API_SITES[site].comments_path(mid, page_no), fallback)
            items = [] if data.get("__not_found__") else API_SITES[site].comments_from(data)
            if items is None:
                raise SiteRefused(502, f"{NAMES[site]} answered in a shape PrinterPilot does not know.", fallback)
            rows = len(data.get("items") or [])
            nxt = str(offset + rows) if rows >= 20 else None
        elif site == "makerworld":
            path = f"{mw.COMMENTS}?designId={quote(str(mid))}&limit=10&msgId=0&msgType=0&offset={offset}"
            data = await self._mw_browser(path, fallback, "comments", context={"offset": offset})
            got = mw.comments_from(data, offset)
            if got is None:
                raise SiteRefused(502, "MakerWorld answered in a shape PrinterPilot does not know.", fallback)
            items, nxt = got
        else:
            data = await self._printables({"operationName": "ModelComments", "query": pr.COMMENTS,
                                           "variables": {"id": str(mid), "limit": 20, "offset": offset}}, fallback, "comments",
                                          context={"offset": offset})
            items = pr.comments_from(data)
            if items is None:
                raise SiteRefused(502, "Printables answered in a shape PrinterPilot does not know.", fallback)
            rows = len(((data.get("data") or {}).get("comments")) or [])
            nxt = str(offset + rows) if rows >= 20 else None
        return self._store(key, {"items": items, "cursor": nxt}, TTL_COMMENTS)

    async def designer(self, site: str, uid: str, cursor: str) -> dict[str, Any]:
        self._check(site)
        uid = str(uid).strip()
        api = API_SITES.get(site)
        fallback = (api.designer_url(uid) or WEB[site]) if api is not None and api.is_username(uid) else WEB[site]
        if not (api.is_username(uid) if api is not None else uid.isdigit()):
            raise SiteRefused(404, "That is not a designer id this site uses.", fallback)
        key = f"designer:{site}:{uid}:{cursor}"
        hit = self._cached(key)
        if hit is not None:
            return hit
        if api is not None:
            page = int(cursor) if str(cursor).isdigit() and int(cursor) > 0 else 1
            user_path, things_path = api.user_paths(uid, page)
            prof = await self._api(site, user_path, fallback)
            if prof.get("__not_found__"):
                raise SiteRefused(404, f"{NAMES[site]} has no designer with that name.", WEB[site])
            designer = api.designer_from(prof)
            data = await self._api(site, things_path, fallback)
            got = api.cards_from(data, page)
        elif site == "makerworld":
            offset = int(cursor) if str(cursor).isdigit() else 0
            prof = await self._mw_browser(mw.PROFILE.format(uid=uid), fallback, "designer")
            designer = mw.designer_from(prof)
            data = await self._mw_browser(mw.PUBLISHED.format(uid=uid) + f"?offset={offset}&limit={mw.PAGE}", fallback, "cards",
                                          context={"offset": offset})
            got = mw.cards_from(data, offset)
        else:
            prof = await self._printables({"operationName": "UserProfile", "query": pr.USER, "variables": {"id": uid}}, fallback, "designer")
            designer = pr.designer_from(prof)
            data = await self._printables({"operationName": "ModelList", "query": pr.LIST,
                                           "variables": {"limit": pr.PAGE, "cursor": cursor or None, "ordering": "-first_publish", "userId": uid}},
                                          fallback, "cards")
            got = pr.cards_from(data)
        if designer is None or got is None:
            raise SiteRefused(502, f"{NAMES[site]} answered in a shape PrinterPilot does not know.", fallback)
        items, nxt, _ = got
        return self._store(key, {"designer": designer, "items": items, "cursor": nxt}, TTL_LIST)

    async def mine(self, site: str, which: str, cursor: str, collection: str = "") -> dict[str, Any]:
        """The person's own lists live in the person's own session: always the client's call.

        MakerWorld "collections" is two calls the phone makes in turn: the folders (no `collection`), then one folder's models
        (`collection` = its id)."""
        self._check(site)
        if which not in ("likes", "collections", "downloads"):
            raise SiteRefused(404, "That is not a list PrinterPilot knows.", WEB[site])
        if site in API_SITES:
            # His own lists need HIS sign-in on that site, which PrinterPilot does not hold (it reads with its own key).
            raise SiteRefused(404, f"PrinterPilot cannot show your own {NAMES[site]} lists yet. They are on {NAMES[site]}.",
                              WEB[site])
        if site == "makerworld":
            offset = int(cursor) if str(cursor).isdigit() else 0
            if which == "collections" and collection:
                if not (collection.isascii() and collection.isdigit()):
                    raise SiteRefused(404, "That is not a collection id MakerWorld uses.", f"{mw.WEB}/my/models")
                path = mw.COLLECTION_DESIGNS.format(cid=collection) + f"?offset={offset}&limit={mw.PAGE}"
                raise FetchViaClient("makerworld", "GET", path, "cards", "Your MakerWorld lists come from your own MakerWorld sign-in.",
                                     f"{mw.WEB}/my/models", context={"offset": offset, "mine": "collection"})
            if which == "collections":
                raise FetchViaClient("makerworld", "GET", mw.MINE["collections"], "collections",
                                     "Your MakerWorld lists come from your own MakerWorld sign-in.", f"{mw.WEB}/my/models",
                                     context={"mine": "collections"})
            path = f"{mw.MINE[which]}?offset={offset}&limit={mw.PAGE}"
            raise FetchViaClient("makerworld", "GET", path, "cards", "Your MakerWorld lists come from your own MakerWorld sign-in.",
                                 f"{mw.WEB}/my/models", context={"offset": offset, "mine": which})
        if which == "downloads":
            raise SiteRefused(404, "Printables does not keep a list of your downloads.", pr.WEB)
        flag = "liked: true" if which == "likes" else "collectedByMe: true"
        query = (pr.LIST.replace("filesType: $filesType, paid: $paid)", f"filesType: $filesType, paid: $paid, {flag})"))
        body = {"operationName": "ModelList", "query": query, "variables": {"limit": pr.PAGE, "cursor": cursor or None, "ordering": "-first_publish"}}
        raise FetchViaClient("printables", "POST", "/graphql/", "cards", "Your Printables lists come from your own Printables sign-in.",
                             pr.WEB, body=body)

    # ---- the client's answers --------------------------------------------------------------------------------
    async def normalise(self, site: str, kind: str, payload: Any, context: dict[str, Any] | None) -> dict[str, Any]:
        self._check(site)
        if site in API_SITES:
            raise SiteRefused(422, f"{NAMES[site]} is read by the hub with its own key; the app never fetches it.", WEB[site])
        ctx = context if isinstance(context, dict) else {}
        offset = int(ctx.get("offset") or 0) if str(ctx.get("offset") or "0").isdigit() else 0
        bad = SiteRefused(422, f"That was not a {NAMES[site]} answer PrinterPilot can read. If the site showed a sign-in "
                               "or a check, complete it in the web view and try again.", WEB[site])
        if kind == "cards":
            got = mw.cards_from(payload, offset) if site == "makerworld" else pr.cards_from(payload)
            if got is None:
                raise bad
            items, nxt, total = got
            if site == "makerworld" and not items:
                rows = mw.rows_in(payload)
                if rows:
                    # ROWS THAT ARE NOT MODELS (a "Collections" list is folders, not designs) used to be dropped one by one and
                    # shown as "Nothing here". They are not nothing: say so, and log the shape so the next fix is built on
                    # what the site really sends rather than a guess.
                    log.warning("makerworld %s answer has %d rows and none is a model; first row keys: %s",
                                ctx.get("mine") or "listing", len(rows), sorted(rows[0].keys())[:20])
                    mine = str(ctx.get("mine") or "")
                    what = f"your {mine}" if mine else "that list"
                    raise SiteRefused(422, f"MakerWorld listed {len(rows)} things in {what} that are not models (they look like "
                                           "folders of models), and PrinterPilot cannot open those yet. They are on MakerWorld.",
                                      f"{mw.WEB}/my/models")
            if site == "printables" and isinstance((payload.get("data") or {}).get("result"), dict):
                nxt = str(offset + len(items)) if len(items) >= pr.PAGE else None
            return self._with_card_fits({"items": items, "cursor": nxt, "total": total, "stale": False,
                                         "notes": list(ctx.get("notes") or [])})
        if kind == "collections":
            if site != "makerworld":
                raise bad
            folders = mw.collections_from(payload)
            if folders is None:
                log.warning("makerworld collections answer is not a list of folders; shape: %s",
                            sorted(payload.keys())[:20] if isinstance(payload, dict) else type(payload).__name__)
                raise bad
            rows = mw.rows_in(payload)
            if rows:
                log.info("makerworld collections: %d folders; first row keys: %s", len(folders), sorted(rows[0].keys())[:25])
            return {"items": [], "cursor": None, "total": len(folders), "stale": False, "notes": [], "collections": folders}
        if kind == "model":
            page = mw.model_page(payload) if site == "makerworld" else pr.model_page(payload)
            if page is None:
                raise bad
            page = await self._with_matches(page)
            self.recent.put(page)
            return self._store(f"model:{site}:{page['id']}", page, TTL_MODEL)
        if kind == "comments":
            if site == "makerworld":
                got = mw.comments_from(payload, offset)
                if got is None:
                    raise bad
                return {"items": got[0], "cursor": got[1]}
            items = pr.comments_from(payload)
            if items is None:
                raise bad
            return {"items": items, "cursor": None}
        if kind == "designer":
            d = mw.designer_from(payload) if site == "makerworld" else pr.designer_from(payload)
            if d is None:
                raise bad
            return {"designer": d}
        if kind == "download":
            if site == "printables":
                url = pr.download_link(payload)
                hosts = pr.DOWNLOAD_HOSTS
            else:
                url = (payload or {}).get("url") if isinstance(payload, dict) else None
                if url is None and isinstance(payload, dict) and isinstance(payload.get("data"), dict):
                    url = payload["data"].get("url")
                hosts = MW_DOWNLOAD_HOSTS
            if not isinstance(url, str):
                raise bad
            if not host_allowed(url, hosts):
                raise SiteRefused(422, f"The download link pointed at {urlparse(url).hostname or 'an unknown address'}, which is not "
                                       f"one of {NAMES[site]}'s own file hosts, so PrinterPilot did not use it.", WEB[site])
            return {"download_url": url, "name": (payload.get("name") if isinstance(payload, dict) else None)}
        raise SiteRefused(422, "kind must be cards, collections, model, comments, designer or download.", WEB[site])

    def recent_cards(self) -> dict[str, Any]:
        return {"items": self.recent.cards()}

    # ---- adding to the Library -------------------------------------------------------------------------------
    async def add(self, site: str, mid: str, body: dict[str, Any], lib: LibraryStore) -> tuple[dict[str, Any], bool]:
        """Download the chosen file and keep it through the SAME `LibraryStore.add` the share sheet uses. Never slices."""
        self._check(site)
        page = await self.model(site, mid)
        fallback = page.get("url") or self._model_url(site, mid)
        designer = (page.get("designer") or {}).get("name") or ""
        lic = page.get("licence") or {}
        thumb = ((page.get("images") or [{}])[0] or {}).get("thumb")
        if site == "myminifactory":
            raise SiteRefused(403, MMF_SIGN_IN, fallback, "Open it on MyMiniFactory, sign in, and tap Download.", kind="sign_in")
        if site in ("printables", "thingiverse"):
            fid = str(body.get("file_id") or "")
            files = page.get("files") or []
            f = next((x for x in files if x.get("id") == fid), None) if fid else \
                next((x for x in files if x.get("kind") in ("3mf", "stl")), None)
            if f is None:
                raise SiteRefused(404, "That file is not on this model's page.", fallback)
            name = safe_file_name(f.get("name") or "model")
            file_key = f["id"]
        else:
            prof = str(body.get("profile_id") or body.get("file_id") or "").replace("profile:", "")
            if not prof:
                # NOTHING NAMED is not "that profile is missing": the app sent no pick (on because the page had not
                # decoded), and the old sentence blamed a profile nobody chose.
                raise SiteRefused(422, "PrinterPilot did not say which print profile to add.", fallback,
                                  "Open the model again and choose a print profile, or open it on MakerWorld.")
            p = next((x for x in page.get("profiles") or [] if x.get("id") == prof), None)
            if p is None:
                raise SiteRefused(404, "That print profile is not on this model's page.", fallback)
            name = safe_file_name(f"{page.get('title') or 'model'} - {p.get('title') or 'profile'}.3mf")
            file_key = f"profile:{prof}"
        try:
            check_suffix(name)
        except LibraryError as e:
            raise SiteRefused(422, f"{name} is not a kind of file the Library can use, so it was not downloaded.", fallback, e.fix)
        cid = f"site:{site}:{page['id']}:{file_key}"
        existing = next((e for e in lib.entries() if e.get("client_id") == cid), None)
        if existing is not None and lib.file_path(existing) is not None:
            return lib.view(existing), False
        if site == "printables":
            url = await self._printables_link(page, file_key, fallback)
            hosts: tuple[str, ...] = pr.DOWNLOAD_HOSTS
        elif site == "thingiverse":
            url = self._tv_link(file_key)
            hosts = tv.DOWNLOAD_HOSTS
        else:
            url = body.get("download_url")
            if not url:
                iid = file_key.split(":", 1)[1]
                raise FetchViaClient("makerworld", "GET", mw.F3MF.format(iid=iid), "download",
                                     "MakerWorld downloads need your MakerWorld sign-in, so the app fetches the link and sends it back.",
                                     fallback, context={"model_id": page["id"], "profile_id": iid})
            hosts = MW_DOWNLOAD_HOSTS
        if not host_allowed(url, hosts):
            raise SiteRefused(422, f"The download link pointed at {urlparse(str(url)).hostname or 'an unknown address'}, which is not "
                                   f"one of {NAMES[site]}'s own file hosts, so PrinterPilot did not use it.", fallback,
                              host=urlparse(str(url)).hostname)
        staged = lib.staging_dir() / f"{time.time_ns()}.part"
        try:
            await self._fetch_file(site, url, staged, self.max_download, fallback)
            meta = {"client_id": cid, "kind": "file", "filename": name, "title": page.get("title"),
                    "source_url": page.get("url"), "source_site": NAMES[site], "author": designer,
                    "license": lic.get("code") or lic.get("name") or "", "thumbnail_url": thumb or ""}
            try:
                return lib.add(meta, staged, name)
            except LibraryError as e:
                raise SiteRefused(e.status, e.reason, fallback, e.fix) from e
        finally:
            lib.discard(staged)

    # ---- shared file fetching --------------------------------------------------------------------------------
    @staticmethod
    def _tv_link(file_key: str) -> str:
        """Thingiverse's TRACKED download (`/files/{id}/download`, a redirect to the CDN): the documented way to fetch a
        file. The CDN itself disallows everything but images in its robots.txt, so it is never asked directly."""
        return f"{tv.API}/files/{quote(file_key.split(':', 1)[1])}/download"

    async def _printables_link(self, page: dict[str, Any], file_key: str, fallback: str) -> str:
        kind_enum = {"stl": "stl", "gcode": "gcode", "sla": "sla", "other": "other"}[file_key.split(":", 1)[0]]
        data = await self._printables({"operationName": "GetDownloadLink", "query": pr.DOWNLOAD,
                                       "variables": {"id": file_key.split(":", 1)[1], "modelId": page["id"],
                                                     "fileType": kind_enum, "source": "model_detail"}}, fallback, "download")
        url = pr.download_link(data)
        if url is None:
            raise SiteRefused(502, "Printables did not give a download link for that file.", fallback)
        return url

    async def _fetch_file(self, site: str, url: str, dest: Path, cap: int, fallback: str) -> dict[str, Any]:
        """One file download, through Courtesy, streamed to `dest`, never more than `cap` bytes."""
        headers = None
        if site == "thingiverse" and host_allowed(url, tv.DOWNLOAD_HOSTS):
            key = self.keys.get("thingiverse")
            if key is None:
                raise SiteRefused(503, NO_KEY["thingiverse"], fallback, kind="no_key")
            headers = {"Authorization": f"Bearer {key}"}

        async def fetch() -> tuple[int, Any, Any]:
            status, info, ra = await (self._download(url, dest, cap, headers=headers) if headers else self._download(url, dest, cap))
            if status in (401, 403, 404, 410):
                # A refused FILE link (expired, or not ours to fetch) is about that one link, not the site asking
                # PrinterPilot to stop: it must not back the whole site off for a day.
                return 200, {"refused": status}, ra
            return status, info, ra
        try:
            _, info = await self.c.request(site, fetch)
        except SiteStopped as e:
            raise SiteRefused(503, e.reason, fallback, kind=e.kind) from e
        if info.get("refused"):
            raise SiteRefused(502, f"{NAMES[site]}'s file server refused that download ({info['refused']}); the link may "
                                   "have expired.", fallback, "Try adding it again, or download it from the site.")
        if info.get("too_big"):
            raise SiteRefused(413, f"That file is larger than {cap // (1024 * 1024)} MB, so PrinterPilot did not keep it.",
                              fallback, "Download it from the site instead.")
        return info

    # ---- does it fit HIS printers? ---------------------------------------------------------------------------
    async def _targets(self) -> list[dict[str, Any]]:
        try:
            return list(await self._beds_src())
        except Exception:      # noqa: BLE001 - not knowing the beds makes every verdict "unknown", never an error page
            return []

    def _fits_doc(self) -> dict[str, Any]:
        try:
            d = json.loads(self._fits_path.read_text())
            return d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            return {}

    def _fits_save(self, d: dict[str, Any]) -> None:
        try:
            self._fits_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self._fits_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(d))
            os.replace(tmp, self._fits_path)
        except OSError:
            pass                                    # losing the fit cache costs one re-measure

    async def _remember_fit(self, site: str, mid: str, fitting: list[str], key: str | None = None,
                            answer: dict[str, Any] | None = None) -> None:
        async with self._fits_lock:
            d = self._fits_doc()
            d.setdefault("models", {})[f"{site}:{mid}"] = fitting
            if key is not None and answer is not None:
                res = d.setdefault("results", {})
                res[key] = answer
                while len(res) > 2000:                # oldest first: dicts keep insertion order
                    res.pop(next(iter(res)))
            self._fits_save(d)

    def _with_card_fits(self, out: dict[str, Any]) -> dict[str, Any]:
        """Cards carry `fits` only when it is already known; a listing never measures anything."""
        known = self._fits_doc().get("models") or {}
        items = [{**c, "fits": known.get(f"{c['site']}:{c['id']}")} for c in out.get("items") or []]
        return {**out, "items": items}

    @staticmethod
    def _signature(targets: list[dict[str, Any]]) -> str:
        parts = []
        for t in sorted(targets, key=lambda t: t["printer_id"]):
            xy = fitmod._bed_xy(t.get("bed"))
            parts.append(f"{t['printer_id']}={xy[0]:g}x{xy[1]:g}x{t.get('height_mm') or 0:g}" if xy else f"{t['printer_id']}=?")
        return ",".join(parts)

    def _prune_files(self) -> None:
        """Keep the measured-model cache to ~200 files and 2 GB, least recently used out first."""
        try:
            files = sorted((p for p in self.files_dir.iterdir() if p.is_file()), key=lambda p: p.stat().st_mtime, reverse=True)
        except OSError:
            return
        total = 0
        for i, p in enumerate(files):
            try:
                total += p.stat().st_size
                if i >= FIT_CACHE_FILES or total > FIT_CACHE_BYTES:
                    p.unlink()
            except OSError:
                pass

    # ---- the model's own file, measured --------------------------------------------------------------------
    @staticmethod
    def _measurable_files(page: dict[str, Any], file_id: str = "") -> list[dict[str, Any]]:
        """A page's STL and 3MF files, best first: an STL (one part, nothing to choose between) before a 3MF, the larger first.
        Only a file whose own NAME says it is a model qualifies, so a Fusion archive or a PDF is never downloaded to be
        measured."""
        files = [f for f in page.get("files") or [] if f.get("kind") in ("stl", "3mf") and (not file_id or f.get("id") == file_id)]
        return sorted(files, key=lambda f: (f["kind"] != "stl", -(f.get("size") or 0)))

    @staticmethod
    def _library_copy(lib: LibraryStore | None, cid: str) -> Path | None:
        """The Library's own copy of this exact site file, when he already added it: nothing is fetched again."""
        if lib is None:
            return None
        try:
            entry = next((e for e in lib.entries() if e.get("client_id") == cid), None)
            return lib.file_path(entry) if entry is not None else None
        except Exception:      # noqa: BLE001 - a Library that cannot be read just means "fetch it"
            return None

    async def _cached_file(self, site: str, name: str, ext: str, url: str | Callable[[], Awaitable[str]], hosts: tuple[str, ...],
                           fallback: str) -> Path:
        """The measured-model cache: `<site>-<name><ext>`, fetched ONCE through Courtesy (the site's rate and daily limits)
        and kept (pruned to ~200 files / 2 GB). Two screens asking at once share one download."""
        path = self.files_dir / f"{site}-{''.join(ch for ch in name if ch.isalnum())}{ext}"
        lock = self._file_locks.setdefault(str(path), asyncio.Lock())
        async with lock:
            if path.exists():
                os.utime(path)                      # most recently used
                return path
            link = url if isinstance(url, str) else await url()
            if not host_allowed(link, hosts):
                raise SiteRefused(422, f"The download link pointed at {urlparse(link).hostname or 'an unknown address'}, which is "
                                       f"not one of {NAMES[site]}'s own file hosts, so PrinterPilot did not use it.", fallback,
                                  host=urlparse(link).hostname)
            self.files_dir.mkdir(parents=True, exist_ok=True)
            part = path.with_suffix(ext + ".part")
            try:
                await self._fetch_file(site, link, part, FIT_FILE_MAX_BYTES, fallback)
                os.replace(part, path)
            finally:
                try:
                    part.unlink()
                except OSError:
                    pass
            self._prune_files()
            return path

    async def measure_file(self, site: str, mid: str, *, file_id: str = "", profile_id: str = "", download_url: str = "",
                           lib: LibraryStore | None = None) -> dict[str, Any]:
        """The hub path of ONE readable model file of this site model, fetched politely and cached: `{path, name, file_id}`.
        This is what `POST /v1/adapt/fits` can then be asked about, because that route only reads files on the hub.

        Printables: the page's STL/3MF files best first; a file that cannot be read (several plates, empty) is passed over
        for the next, up to three. MakerWorld: one print profile's 3MF, which MakerWorld gives only to a signed-in account, so
        the CLIENT supplies `download_url` (the same hand-over as `add`); without one, and with nothing already held, it is
        the `fetch_via_client` 409. A copy already in the Library is used as it is. Raises `Unmeasurable` (422) with the
        reason in plain words, `SiteRefused` for the site's own refusals."""
        self._check(site)
        page = await self.model(site, mid)
        fallback = page.get("url") or self._model_url(site, mid)
        if site == "makerworld":
            return await self._measure_makerworld(page, profile_id or file_id, download_url, lib, fallback)
        if site == "myminifactory":
            raise Unmeasurable("MyMiniFactory gives its files only to a signed-in account, so PrinterPilot cannot measure this "
                               "model until you download it.", fallback)
        cands = self._measurable_files(page, file_id)
        if not cands:
            raise Unmeasurable("This model has no STL or 3MF file PrinterPilot can measure.", fallback)
        why = ""
        for f in cands[:MEASURE_TRIES]:
            ext = ".stl" if f["kind"] == "stl" else ".3mf"
            path = self._library_copy(lib, f"site:{site}:{page['id']}:{f['id']}")
            if path is None:
                if (f.get("size") or 0) > FIT_FILE_MAX_BYTES:
                    why = why or (f"Its file is {f['size'] / 2**20:.0f} MB, more than PrinterPilot downloads just to measure "
                                  f"({FIT_FILE_MAX_BYTES // 2**20} MB).")
                    continue
                if site == "thingiverse":
                    path = await self._cached_file(site, f["id"], ext, self._tv_link(f["id"]), tv.DOWNLOAD_HOSTS, fallback)
                else:
                    path = await self._cached_file(site, f["id"], ext, lambda f=f: self._printables_link(page, f["id"], fallback),
                                                   pr.DOWNLOAD_HOSTS, fallback)
            bad = await asyncio.to_thread(fitmod.unreadable_reason, path)
            if bad is None:
                return {"path": str(path), "name": f.get("name") or path.name, "file_id": f["id"]}
            why = why or bad
        raise Unmeasurable(why or "PrinterPilot could not read this model's file.", fallback)

    async def _measure_makerworld(self, page: dict[str, Any], profile_id: str, download_url: str, lib: LibraryStore | None,
                                  fallback: str) -> dict[str, Any]:
        profiles = page.get("profiles") or []
        want = str(profile_id or "").replace("profile:", "")
        p = next((x for x in profiles if x.get("id") == want), None) if want else (profiles[0] if profiles else None)
        if p is None:
            raise Unmeasurable("This model has no print profile PrinterPilot can measure.", fallback)
        iid = str(p["id"])
        name = safe_file_name(f"{page.get('title') or 'model'} - {p.get('title') or 'profile'}.3mf")
        path = self._library_copy(lib, f"site:makerworld:{page['id']}:profile:{iid}")
        if path is None:
            cached = self.files_dir / f"makerworld-{''.join(ch for ch in iid if ch.isalnum())}.3mf"
            if cached.exists():
                path = await self._cached_file("makerworld", iid, ".3mf", "", MW_DOWNLOAD_HOSTS, fallback)
            elif not download_url:
                raise FetchViaClient("makerworld", "GET", mw.F3MF.format(iid=iid), "download",
                                     "MakerWorld downloads need your MakerWorld sign-in, so the app fetches the link and sends it back.",
                                     fallback, context={"model_id": page["id"], "profile_id": iid})
            else:
                path = await self._cached_file("makerworld", iid, ".3mf", download_url, MW_DOWNLOAD_HOSTS, fallback)
        bad = await asyncio.to_thread(fitmod.unreadable_reason, path)
        if bad is not None:
            raise Unmeasurable(bad, fallback)
        return {"path": str(path), "name": name, "file_id": f"profile:{iid}"}

    async def _smallest_readable(self, site: str, mid: str, cands: list[dict[str, Any]], measured_id: str,
                                 targets: list[dict[str, Any]]) -> dict[str, Any] | None:
        """The page's SMALLEST readable model file other than the one already measured, measured against `targets`:
        `{name, rows}` or None. A model sold in sized variants (a 300 mm and a 200 mm pegboard) is measured at its largest
        first, so "too big" there may only mean "the big one". Smallest by file size is a guide, not a promise about
        dimensions, which is why the answer names the file rather than claiming a scale."""
        # SAME KIND ONLY. A model page also carries accessories (a bolt, a nut) and a 3MF beside its STLs; the smallest file of a
        # different kind is a different part, not a smaller version, and saying "a smaller one fits" of it would be wrong.
        kind = next((f.get("kind") for f in cands if f["id"] == measured_id), None)
        others = sorted((f for f in cands if f["id"] != measured_id and f.get("kind") == kind), key=lambda f: f.get("size") or 0)
        for f in others[:MEASURE_TRIES]:
            try:
                got = await self.measure_file(site, mid, file_id=f["id"])
            except (Unmeasurable, SiteRefused):
                continue
            rows = await asyncio.to_thread(fitmod.file_rows, Path(got["path"]), targets)
            return {"name": got["name"], "rows": rows}
        return None

    async def fits(self, site: str, mid: str) -> dict[str, Any]:
        """`{"printers": [{printer_id, name, verdict, copies, basis}], "headline", "source"}` for HIS printers."""
        self._check(site)
        page = await self.model(site, mid)
        targets = await self._targets()
        if not targets:
            return {"printers": [], "headline": "Add a printer to see whether this fits.", "source": None}
        if site == "makerworld":
            rows = fitmod.makerworld_rows(page, targets)
            await self._remember_fit(site, page["id"], [r["printer_id"] for r in rows if r["verdict"] == "fits"])
            return {"printers": rows, "headline": fitmod.headline(rows), "source": "profiles"}

        def unknown(why: str) -> dict[str, Any]:
            rows = [{"printer_id": t["printer_id"], "name": t["name"], "verdict": "unknown", "copies": None, "basis": why}
                    for t in targets]
            return {"printers": rows, "headline": fitmod.headline(rows), "source": None}

        cands = self._measurable_files(page)
        if not cands:
            return unknown("This model has no STL or 3MF file PrinterPilot can measure.")
        key = f"{site}:{page['id']}:{cands[0]['id']}:{self._signature(targets)}:v2"      # v2: carries the smaller-file check
        hit = (self._fits_doc().get("results") or {}).get(key)
        if hit is not None:
            return hit
        try:
            got = await self.measure_file(site, mid)
        except Unmeasurable as e:
            return unknown(e.reason)
        rows = await asyncio.to_thread(fitmod.file_rows, Path(got["path"]), targets)
        if any(r["verdict"] == "too_big" for r in rows) and len(cands) > 1:
            small = await self._smallest_readable(site, mid, cands, got["file_id"], targets)
            fitmod.note_variants(rows, measured=got["name"], files=len(cands), small=small)
        answer = {"printers": rows, "headline": fitmod.headline(rows), "source": {"file_id": got["file_id"], "name": got["name"]}}
        await self._remember_fit(site, page["id"], [r["printer_id"] for r in rows if r["verdict"] == "fits"], key, answer)
        return answer
