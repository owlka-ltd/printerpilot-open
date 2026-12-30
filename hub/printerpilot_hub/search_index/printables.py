"""Printables, asked the way its own search box asks.

WHAT THIS CALLS. `https://api.printables.com/graphql/`, the endpoint Printables' own website calls. It is NOT a published API: there is
no documentation, key or programme, and it can change or stop without notice. It answers a plain request with no token and no
challenge. If it ever shows a check, that is the person's to pass on the website, never ours to solve.

It says what it is (`USER_AGENT`, never a browser's) and sends one request for one search. `live.py` holds the pacing, the daily cap and
the robots.txt check. robots.txt on www.printables.com disallows only `/world/`.
"""
from __future__ import annotations

import re
from typing import Any

from .base import IndexItem

ENDPOINT = "https://api.printables.com/graphql/"
USER_AGENT = "PrinterPilot/1.0"
PAGE_SIZE = 36

QUERY = """query Search($q: String!, $limit: Int, $cursor: Int) {
  result: searchPrints3(query: $q, printType: print, limit: $limit, offset: $cursor, ordering: best_match) {
    totalCount
    items { id name slug summary likesCount downloadCount ratingAvg datePublished
            category { path { nameEn } } image { filePath } user { handle } }
  }
}"""


def to_item(raw: dict[str, Any], now: str) -> IndexItem | None:
    try:
        pid, slug, name = str(raw["id"]), str(raw.get("slug") or ""), str(raw["name"]).strip()
    except (KeyError, TypeError):
        return None
    if not pid or not name:
        return None
    path = [p.get("nameEn") for p in (raw.get("category") or {}).get("path") or [] if isinstance(p, dict) and p.get("nameEn")]
    image = (raw.get("image") or {}).get("filePath") or ""
    try:
        rating = float(raw.get("ratingAvg") or 0)
    except (TypeError, ValueError):
        rating = 0.0
    return IndexItem(
        source="printables", source_id=pid, title=name, summary=str(raw.get("summary") or "").strip()[:400],
        category=" / ".join(path), url=f"https://www.printables.com/model/{pid}" + (f"-{slug}" if slug else ""),
        thumb_url=thumb_variant(image),
        likes=int(raw.get("likesCount") or 0), downloads=int(raw.get("downloadCount") or 0),
        rating=rating, published=str(raw.get("datePublished") or ""),
        designer=str((raw.get("user") or {}).get("handle") or ""), fetched_at=now)


def thumb_variant(file_path: str) -> str:
    """The small WebP Printables' own search cards use for an image, or "" if the path is not the shape we know.
    `media/prints/ID/images/HASH/name.png` -> `media/prints/ID/images/HASH/thumbs/inside/640x480/png/name.webp`."""
    m = re.match(r"^(media/prints/\d+/images/[^/]+)/([^/]+)\.([A-Za-z0-9]+)$", file_path or "")
    if not m:
        return ""
    return f"https://media.printables.com/{m.group(1)}/thumbs/inside/640x480/{m.group(3).lower()}/{m.group(2)}.webp"
