"""AI search over the two sites read through their PUBLISHED APIs with PrinterPilot's own key (Thingiverse, MyMiniFactory).

The new sources must be "included in the AI search". `ask/agentic.py` fans each planned query out to every site in a dict of searchers
that each answer `search(query) -> list[IndexItem]`; MakerWorld and Printables have their own in `search_index/live.py`. These two
reuse the hub's ONE `SitesService` (its key, pacing, daily cap, robots rule and caches), so the AI search is exactly as polite as
browsing, and each result keeps its site (`IndexItem.source`) so it is attributed.

A refusal (no key yet, a key refused, a site backing off) becomes the `SiteStopped` the loop already reports as "not searched",
never an error and never a silent gap. THREAT MODEL: accidents, not a hostile site.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from ..search_index.base import IndexItem
from ..search_index.live import SiteStopped
from .service import NAMES, FetchViaClient, SiteRefused

PER_QUERY = 30


def to_item(card: dict[str, Any], stamp: str) -> IndexItem | None:
    """A contract card -> the index row the AI search judges. None for a card without an id or title."""
    if not card.get("id") or not card.get("title"):
        return None
    d = card.get("designer") or {}
    return IndexItem(source=str(card["site"]), source_id=str(card["id"]), title=str(card["title"]), summary="", category="",
                     url=str(card.get("url") or ""), thumb_url=str(card.get("image") or ""),
                     likes=int(card.get("likes") or 0), downloads=int(card.get("downloads") or 0),
                     rating=float(card.get("rating") or 0.0), published="", designer=str(d.get("name") or ""),
                     fetched_at=stamp, extra=json.dumps({"paid": bool(card.get("paid"))}))


class KeyedSiteLive:
    def __init__(self, sites: Any, name: str):
        self.sites, self.name = sites, name

    async def search(self, query: str, limit: int = PER_QUERY) -> list[IndexItem]:
        try:
            page = await self.sites.models(self.name, {"q": query})
        except SiteRefused as e:
            raise SiteStopped(f"{NAMES[self.name]} was not searched: {e.reason}", str(e.extra.get("kind") or "outage")) from e
        except FetchViaClient as e:              # never raised for these sites; said plainly if it ever is
            raise SiteStopped(f"{NAMES[self.name]} was not searched: {e}", "absent") from e
        stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
        return [i for i in (to_item(c, stamp) for c in (page.get("items") or [])[:limit]) if i is not None]

    async def close(self) -> None:
        return None                              # the SitesService is shared; nothing of its own to close
