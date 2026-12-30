"""MakerWorld, reached through a browser that belongs to a person.

WHY A BROWSER. MakerWorld answers a plain HTTP request with a Cloudflare challenge (403, "Just a moment...") and has no published API.
Its own web pages call `/api/v1/...` from inside a browser that has already passed that check. This module asks such a browser, one the
PERSON opened and cleared, to make those same calls, and reads the JSON.

WE NEVER PRETEND TO BE A PERSON. The browser is the person's own, with its own User-Agent; nothing is forged. If it is shown a
challenge, the reply is not JSON, and the search STOPS with a sentence. It does not wait the challenge out, solve it or retry; the
person clears it in that browser when they choose.

ONE REQUEST PER SEARCH. Nothing here follows links, walks to the end of a list or runs unasked; `live.py` holds the pacing, the daily cap
and the robots.txt check. `PageFetcher` is the seam: `ChromeFetcher` is the one that uses a desktop Chrome.
"""
from __future__ import annotations

import asyncio
import json
import re
from typing import Any, Protocol
from urllib.parse import quote

from .base import IndexItem

ORIGIN = "https://makerworld.com"
LIST_PATH = "/api/v1/search-service/select/design2"
PAGE_SIZE = 40
THUMB_SUFFIX = "?x-oss-process=image/resize,w_400/format,webp"     # the 400 px WebP MakerWorld's own cards use (21 KB vs 1 MB)


class PageFetcher(Protocol):
    async def fetch_json(self, path: str) -> tuple[int, Any]:
        """GET `path` on the site's own origin inside a person's browser session. (status, parsed JSON) or (status, None)
        when the reply was not JSON, which is how a bot check shows up."""

    async def fetch_text(self, path: str) -> tuple[int, str]: ...

    async def close(self) -> None: ...


def robots_allows(robots_text: str, path: str) -> bool:
    """Whether `path` is allowed for a generic crawler by this robots.txt (`User-agent: *` group; * and $ in patterns)."""
    rules: list[tuple[bool, str]] = []
    applies = False
    for line in robots_text.splitlines():
        line = line.split("#", 1)[0].strip()
        if ":" not in line:
            continue
        k, v = (x.strip() for x in line.split(":", 1))
        k = k.lower()
        if k == "user-agent":
            applies = v == "*"
        elif applies and k in ("allow", "disallow") and v:
            rules.append((k == "allow", v))
    best: tuple[int, bool] = (-1, True)
    for allow, pat in rules:
        rx = re.escape(pat).replace(r"\*", ".*")
        if rx.endswith(r"\$"):
            rx = rx[:-2] + "$"
        if re.match(rx, path) and len(pat) > best[0]:
            best = (len(pat), allow)
    return best[1]


def to_item(h: dict[str, Any], now: str) -> IndexItem | None:
    try:
        did, title = str(h["id"]), str(h["title"]).strip()
    except (KeyError, TypeError):
        return None
    if not did or not title:
        return None
    slug = str(h.get("slug") or "")
    cover = str(h.get("cover") or "")
    return IndexItem(
        source="makerworld", source_id=did, title=title, summary="", category="",
        url=f"{ORIGIN}/en/models/{did}" + (f"-{slug}" if slug else ""),
        thumb_url=cover + THUMB_SUFFIX if cover.startswith("https://") else "",
        likes=int(h.get("likeCount") or 0), downloads=int(h.get("downloadCount") or 0), rating=float(h.get("score") or 0),
        published=str(h.get("createTime") or ""), designer=str((h.get("designCreator") or {}).get("name") or ""), fetched_at=now)


class ChromeFetcher:
    """The person's own Chrome on this computer, started with DevTools on 127.0.0.1:9222. Opens ONE tab on makerworld.com, runs `fetch` inside it,
    and closes that tab (only that one) when done. It does not pass or alter any check: it uses whatever the browser holds."""

    def __init__(self, base: str = "http://127.0.0.1:9222", timeout: float = 60.0):
        self.base = base
        self.timeout = timeout                  # one call may never take longer: a search must not hang in silence
        self._session: Any = None
        self._ws: Any = None
        self._tab_id: str | None = None
        self._n = 0

    async def _open(self) -> None:
        import aiohttp
        self._session = aiohttp.ClientSession()
        async with self._session.put(f"{self.base}/json/new?{quote(ORIGIN + '/en/')}") as r:
            tab = await r.json()
        self._tab_id = tab["id"]
        self._ws = await self._session.ws_connect(tab["webSocketDebuggerUrl"], max_msg_size=0)
        await asyncio.sleep(8)                                          # let the page (and any check it shows) settle

    async def _eval(self, expr: str) -> Any:
        """Run `expr` in the tab. Raises TimeoutError if no answer comes in `self.timeout` seconds, ConnectionError if the
        browser goes away. The search turns either into a sentence and stops; it never waits for ever."""
        import aiohttp
        try:
            return await asyncio.wait_for(self._eval_once(expr, aiohttp), self.timeout)
        except asyncio.TimeoutError as e:
            raise TimeoutError(f"the browser gave no answer in {self.timeout:.0f} seconds") from e

    async def _eval_once(self, expr: str, aiohttp: Any) -> Any:
        if self._ws is None:
            await self._open()
        self._n += 1
        n = self._n
        await self._ws.send_str(json.dumps({"id": n, "method": "Runtime.evaluate",
                                            "params": {"expression": expr, "awaitPromise": True, "returnByValue": True}}))
        while True:
            m = await self._ws.receive()
            if m.type in (aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.CLOSING, aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.ERROR):
                raise ConnectionError("the browser closed the connection")
            if m.type != aiohttp.WSMsgType.TEXT:
                continue
            msg = json.loads(m.data)
            if msg.get("id") == n:
                return (msg.get("result") or {}).get("result", {}).get("value")

    async def fetch_json(self, path: str) -> tuple[int, Any]:
        v = await self._eval("(()=>{const c=new AbortController();setTimeout(()=>c.abort(),%d);"
                             "return fetch(%s,{credentials:'include',signal:c.signal}).then(async r=>{const t=await r.text();let j=null;"
                             "try{j=JSON.parse(t)}catch(e){};return {s:r.status,j:j,b:t.length}})"
                             ".catch(e=>({s:-1,n:String(e&&e.name)}))})()"
                             % (int(self.timeout * 1000 * 0.75), json.dumps(path)))
        if not isinstance(v, dict):
            return 0, None
        if v.get("s") == -1:                    # the page's own fetch failed or was aborted: that is NOT an HTTP status
            raise TimeoutError("the browser's request got no answer in time") if v.get("n") == "AbortError" \
                else ConnectionError(f"the browser's request failed ({v.get('n')})")
        return int(v.get("s") or 0), v.get("j")

    async def fetch_text(self, path: str) -> tuple[int, str]:
        v = await self._eval("fetch(%s).then(async r=>({s:r.status,t:await r.text()}))" % json.dumps(path))
        return (int(v["s"]), str(v["t"])) if isinstance(v, dict) else (0, "")

    async def close(self) -> None:
        if self._ws is not None:
            await self._ws.close()
        if self._session is not None:
            if self._tab_id:
                try:
                    async with self._session.get(f"{self.base}/json/close/{self._tab_id}"):
                        pass
                except Exception:
                    pass
            await self._session.close()
        self._ws = self._session = self._tab_id = None
